"""Replay tests on recorded fixtures, at least one per task (conventions §10).

``/add-endpoint`` and ``/record-fixture`` add them.
"""

import inspect
import json
from collections.abc import Callable
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
import respx
from xippios.core import (
    Answer,
    InvalidRequestError,
    NotFoundError,
    PackagedList,
    UnknownCode,
    parse,
)
from xippios.core.testing import (
    ReplayFixture,
    fixture_path,
    load_fixture,
    mcp_call,
    mcp_call_text,
    sent_urls,
)
from xippios.usda.fas import NoDataForYear

from xippios.usda.esr import (
    api,
    tasks,
)
from xippios.usda.esr import mcp as esr_mcp
from xippios.usda.esr._client import BASE_URL, config
from xippios.usda.esr.api.get_data_release_info import ReleaseList
from xippios.usda.esr.enums import UnitId
from xippios.usda.esr.mcp import server
from xippios.usda.esr.models import DataReleaseInfo
from xippios.usda.esr.params import PACKAGE, latest_market_year

FIXTURES = Path(__file__).parent / "fixtures"


def test_the_package_exports_the_tasks() -> None:
    assert tasks.__all__ == [
        "get_exports",
        "get_release_dates",
        "get_weekly_series",
        "list_commodities",
        "list_countries",
        "list_regions",
        "list_units_of_measure",
    ]


POSITIONAL, KEYWORD = inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY


@pytest.mark.parametrize(
    ("name", "form"),
    [
        (
            "get_exports",
            [
                ("commodity_code", POSITIONAL),
                ("market_year", POSITIONAL),
                ("country_code", KEYWORD),
                ("week_ending_date", KEYWORD),
            ],
        ),
        (
            "get_weekly_series",
            [
                ("commodity_code", POSITIONAL),
                ("country_code", POSITIONAL),
                ("start_year", KEYWORD),
                ("end_year", KEYWORD),
            ],
        ),
        ("get_release_dates", [("commodity_code", KEYWORD), ("since", KEYWORD)]),
        ("list_countries", [("region_id", KEYWORD), ("search", KEYWORD)]),
        ("list_commodities", [("search", KEYWORD)]),
    ],
)
def test_the_arguments_that_name_a_record_come_first_and_the_rest_by_name(
    name: str, form: list[tuple[str, inspect._ParameterKind]]
) -> None:
    """The arguments that identify a record are positional in the order of upstream's path,
    and every optional filter and every argument of the package's own is keyword-only, in the
    sync task and its async form alike (https://github.com/xippios/sdk-usda-esr/issues/60, part
    1; https://github.com/xippios/sdk-usda-esr/issues/68)."""
    for function in (getattr(tasks, name), getattr(tasks, f"{name}_async")):
        parameters = inspect.signature(function).parameters.values()
        assert [(p.name, p.kind) for p in parameters] == form


def test_a_filter_passed_by_position_is_refused_before_any_request(
    respx_mock: respx.MockRouter,
) -> None:
    """The five call forms of 0.3.0 that passed a filter or a year of the range by position
    now raise ``TypeError`` in Python, before a request; respx is active with no routes
    mounted, so any upstream call would fail loudly."""
    calls: list[Callable[[], object]] = [
        lambda: tasks.get_exports(WHEAT_WHITE, 2024, CANADA),  # type: ignore[call-arg]
        lambda: tasks.get_weekly_series(WHEAT_WHITE, CANADA, 2023, 2024),  # type: ignore[call-arg]
        lambda: tasks.get_release_dates(RELEASED),  # type: ignore[call-arg, arg-type]
        lambda: tasks.list_countries(11),  # type: ignore[call-arg]
        lambda: tasks.list_commodities("wheat"),  # type: ignore[call-arg]
    ]
    for call in calls:
        with pytest.raises(TypeError, match="positional argument"):
            call()
    assert not respx_mock.calls


def test_get_exports_has_a_paged_cap_that_keeps_the_newest_weeks() -> None:
    """The family's bounds, a note of its own, and a paged cap that keeps the last rows: a
    continuation is the cache's answer and costs upstream nothing (conventions §8; sdk-core
    ADR-0061, decision 9), and the rows run oldest week first, so a cut answer shows the
    newest weeks (https://github.com/xippios/sdk-usda-esr/issues/28). The list tasks' caps are
    checked in ``test_lists.py``, the weekly series' in ``test_series.py``."""
    assert set(tasks.MCP_CAPS) == {
        "get_exports",
        "get_release_dates",
        "get_weekly_series",
        "list_commodities",
        "list_countries",
    }
    cap = tasks.MCP_CAPS["get_exports"]
    assert (cap.max_rows, cap.max_bytes) == (200, 65_536), "the family's bounds"
    assert (cap.paged, cap.keep) == (True, "last")
    assert cap.note is not None
    assert "country_code" in cap.note


WEEKS_IN_A_MARKET_YEAR = 55
"""The most week endings that fall within a market year and the six days on either side of it,
where a week that straddles two market years comes in each: 366 + 12 days hold at most 55
Thursdays. The recordings hold 53 and 54."""


def test_the_paged_exports_answer_stays_under_the_cache_bound() -> None:
    """A paged continuation is the cache's answer only while the answer stays under the
    client's ``cache_max_bytes`` (conventions §8; https://github.com/xippios/sdk-core/issues/608).
    One call of ``get_exports`` fetches one market year of every destination: at most every
    country of the packaged list, 211, by 55 week endings, each row at most as wide as the widest
    recorded compact row, 303 bytes, so some 3.5 MB, under the 8 MiB bound. The widest answer
    measured, wheat HRW 2024, was 319,532 bytes (``docs/upstream/OBSERVED.md``)."""
    countries = len(PackagedList.load(PACKAGE, "countries").records)
    widest = max(
        len(json.dumps(row, separators=(",", ":"))) + 1
        for wrapper in (COUNTRY, ALL)
        for case in (
            ("wheat_white_canada_2023", "wheat_white_canada_2024")
            if wrapper == COUNTRY
            else ("cottonseed_2024", "wheat_white_2027")
        )
        for row in json.loads(load_fixture(fixture_path(FIXTURES, wrapper, case)).response.body)
    )
    assert (countries, widest) == (211, 303), "the measurement as the docstring states it"
    assert countries * WEEKS_IN_A_MARKET_YEAR * widest < config.cache_max_bytes == 8 * 2**20


def test_get_release_dates_has_a_note_only_cap_naming_since() -> None:
    """A filtered tool names its filter in its cap's note even when its answer fits, as
    ``list_commodities`` names ``search`` (conventions §8, sdk-core ADR-0038)."""
    cap = tasks.MCP_CAPS["get_release_dates"]
    assert (cap.max_rows, cap.max_bytes) == (200, 65_536), "a note-only cap"
    assert cap.note is not None
    assert cap.note.startswith("pass since, ")
    assert '"2026-10-22T08:30:42.67"' in cap.note


WHEAT_WHITE, COTTONSEED, RYE = 104, 1201, 501
CANADA = 1220
COUNTRY = "get_country_data"
ALL = "get_all_countries_data"
RELEASES = "get_data_release_info"
EXPORTS = f"{BASE_URL}/api/esr/exports/commodityCode"
RELEASE_DATES = f"{BASE_URL}/api/esr/datareleasedates"
RELEASED = "2026-10-22T08:30:42.67"
"""The one ``releaseTimeStamp`` of all 44 records of ``get_data_release_info/all``, as printed."""
A_SECOND_EARLIER = "2026-10-22T08:30:41.67"


def test_get_exports_for_one_country(replay_fixture: Callable[[str, str], respx.Route]) -> None:
    route = replay_fixture(COUNTRY, "wheat_white_canada_2024")
    result = tasks.get_exports(WHEAT_WHITE, 2024, country_code=CANADA)
    assert sent_urls(route) == [f"{EXPORTS}/104/countryCode/1220/marketYear/2024"], (
        "one call: a market year before the calendar year reads no release list"
    )
    assert len(result.data) == 54
    assert {(r.commodity_code, r.country_code, r.unit_id) for r in result.data} == {
        (104, 1220, UnitId.METRIC_TONS)
    }
    # wheat's market year 2024 runs June 2023 to May 2024; the last week ends in June
    assert result.data[0].week_ending_date == date(2023, 6, 1)
    assert result.meta.source == "usda-esr"
    assert result.meta.endpoint == "ESRData_GetCountryData"
    assert result.meta.request == {"commodity_code": 104, "market_year": 2024, "country_code": 1220}
    assert result.meta.vintage is None, (
        "ESR states no release for the records answered; a week computed from them is none"
    )
    assert result.meta.names == {
        "commodity_code": {"104": "Wheat - White"},
        "country_code": {"1220": "CANADA"},
        "unit_id": {"1": "Metric Tons"},
    }, "the codes of the rows, named by the record's model (sdk-usda-esr#30, #85)"
    assert result.meta.notes == []
    assert result.meta.published_at is None
    assert result.meta.total is None
    assert result.meta.retrieved_at.tzinfo is not None


def test_get_exports_for_every_country(replay_fixture: Callable[[str, str], respx.Route]) -> None:
    route = replay_fixture(ALL, "cottonseed_2024")
    result = tasks.get_exports(COTTONSEED, 2024)
    assert sent_urls(route) == [f"{EXPORTS}/1201/allCountries/marketYear/2024"]
    assert result.meta.endpoint == "ESRData_GetAllCountriesData"
    assert result.meta.request == {"commodity_code": 1201, "market_year": 2024}, (
        "country_code left None is left out (sdk-core ADR-0041, decision 3)"
    )
    assert len(result.data) == 498
    assert len({r.country_code for r in result.data}) == 11
    assert set(result.meta.names) == {"commodity_code", "country_code", "unit_id"}
    assert result.meta.names["commodity_code"] == {"1201": "Cottonseed"}, "named (#85)"
    assert result.meta.names["country_code"]["5880"] == "JAPAN", "every destination named"
    assert len(result.meta.names["country_code"]) == 11
    assert result.meta.vintage is None, "left empty, as for one country"
    assert result.meta.published_at is None


def test_an_empty_answer_for_one_country_names_the_country(
    replay_fixture: ReplayFixture,
) -> None:
    """An answer without rows for one destination names the country asked for, as every
    answer names the country it stands for (conventions §4;
    https://github.com/xippios/sdk-usda-esr/issues/30). The recorded body of ``year_2099``
    (HTTP 200, ``[]``) served at 2024's URL of the same pair, which upstream answers alike for
    a year without exports.
    Each recording served at another URL is NOT RECORDED there (conventions §10, kind 3).
    """
    route = replay_fixture(
        COUNTRY, "year_2099", url=f"{EXPORTS}/104/countryCode/1220/marketYear/2024"
    )
    result = tasks.get_exports(WHEAT_WHITE, 2024, country_code=CANADA)
    assert route.call_count == 1
    assert result.data == []
    assert result.meta.names == {
        "commodity_code": {"104": "Wheat - White"},
        "country_code": {"1220": "CANADA"},
    }, "the commodity and the country asked for, though no row names them (#85)"


def test_valid_codes_without_exports_are_an_empty_result(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """Recorded: rye for market year 2024 answers 200 with ``[]``. Empty means empty, not an
    error: no vintage, nothing else fetched."""
    route = replay_fixture(ALL, "rye_2024")
    result = tasks.get_exports(RYE, 2024)
    assert result.data == []
    assert result.meta.notes == [], "no note: the note marks a market year ESR lacks (#88)"
    assert (result.meta.vintage, result.meta.published_at) == (None, None)
    assert result.meta.request == {"commodity_code": 501, "market_year": 2024}
    assert result.meta.names == {"commodity_code": {"501": "Rye"}}, (
        "every country at once and no rows: the commodity asked for alone is named (#85)"
    )
    assert route.call_count == 1


def test_a_commodity_of_the_unit_number_without_exports_in_2025(
    replay_fixture: ReplayFixture,
) -> None:
    """Recorded 2026-12-04: cattle hides cut into croupons (1604), one of the three
    commodities whose unit is NUMBER (4), answer ``[]`` to every country in market year 2025;
    the unit's records come from 1606 (``UNITS``; ``docs/upstream/OBSERVED.md``, "The
    quantities in each unit")."""
    route = replay_fixture(ALL, "hides_1604_2025")
    result = tasks.get_exports(1604, 2025)
    assert sent_urls(route) == [f"{EXPORTS}/1604/allCountries/marketYear/2025"]
    assert result.data == []
    assert result.meta.notes == []
    assert set(result.meta.names) == {"commodity_code"}
    assert route.call_count == 1


UNITS = {
    UnitId.METRIC_TONS: ("beef_muscle_cuts_2025", 1701, 2025, None, "Metric Tons"),
    UnitId.RUNNING_BALES: ("all_upland_cotton_2026", 1404, 2026, None, "Running Bales"),
    UnitId.PIECES: ("hides_1601_2025", 1601, 2025, None, "Pieces"),
    UnitId.NUMBER: ("hides_1606_2025", 1606, 2025, None, "NUMBER"),
    UnitId.POUNDS: ("hides_1605_2025", 1605, 2025, 71, "Pounds"),
}
"""Each unit an every-country recording of 2026-12-04 holds: its case, commodity and market
year, the records of a recording kept whole and the unit's packaged name. The recordings of
1404, 1601, 1606 and 1701 are cut to their newest weeks, so a test asserts their shape and
never their size (conventions §10); that of 1605 keeps its whole answer of 71 records. NUMBER
(4) comes from 1606, since 1604 answered ``[]``."""


def test_the_recordings_hold_every_unit() -> None:
    """Every member of ``UnitId``, the packaged units, has an exports recording whose records
    come in it (https://github.com/xippios/sdk-usda-esr/issues/25)."""
    assert set(UNITS) == set(UnitId)


@pytest.mark.usefixtures("in_2026")
@pytest.mark.parametrize("unit", list(UNITS), ids=lambda unit: unit.name.lower())
def test_each_unit_recorded_comes_in_whole_numbers(
    replay_fixture: ReplayFixture, unit: UnitId
) -> None:
    """The eight quantities of every record come as whole numbers in each unit recorded, none
    null, and the model reads them as ``Decimal`` unchanged: a null or a fraction would change
    the model, and none came (https://github.com/xippios/sdk-usda-esr/issues/25). A cut
    recording is asserted by its shape, the commodity, the unit and the eight quantities of
    each record, and the one kept whole by its count too (conventions §10). Market year 2026 of
    All Upland Cotton reads the release list in 2026; its current market year there is 2027, so
    no release is named."""
    case, commodity_code, market_year, whole, name = UNITS[unit]
    if market_year == 2026:
        replay_fixture(RELEASES, "all")
    route = replay_fixture(ALL, case)
    result = tasks.get_exports(commodity_code, market_year)
    assert sent_urls(route) == [f"{EXPORTS}/{commodity_code}/allCountries/marketYear/{market_year}"]
    assert result.data, "records in the unit"
    if whole is not None:
        assert len(result.data) == whole, "the whole answer"
    assert {(r.commodity_code, r.unit_id) for r in result.data} == {(commodity_code, unit)}
    assert result.meta.names["unit_id"] == {str(unit.value): name}
    quantities = [
        value
        for record in result.data
        for value in record.model_dump().values()
        if isinstance(value, Decimal)
    ]
    assert len(quantities) == 8 * len(result.data), "eight quantities in each record, none null"
    assert all(value == value.to_integral_value() for value in quantities), "whole numbers"
    assert (result.meta.vintage, result.meta.published_at) == (None, None)


def test_no_release_has_no_newest_release() -> None:
    """No computed week stands in for a vintage any more: ``_vintage`` left with it
    (https://github.com/xippios/sdk-usda-esr/issues/67)."""
    assert not hasattr(tasks, "_vintage")
    assert tasks._newest([]) is None, "no release: vintage and published_at None"


def test_get_release_dates(replay_fixture: Callable[[str, str], respx.Route]) -> None:
    route = replay_fixture(RELEASES, "all")
    result = tasks.get_release_dates()
    assert sent_urls(route) == [f"{BASE_URL}/api/esr/datareleasedates"]
    assert len(result.data) == 44
    assert result.meta.endpoint == "ESRData_GetDataReleaseInfo"
    assert result.meta.request == {}
    assert result.meta.vintage == "2026-10-22T08:30:42.67", (
        "the latest releaseTimeStamp's text as upstream prints it, two fractional digits"
    )
    assert result.meta.published_at == datetime(2026, 10, 22, 8, 30, 42, 670000)
    assert result.meta.published_at.tzinfo is None, "the snapshot states no time zone"
    assert result.meta.published_at_naive is True
    wheat = next(r for r in result.data if r.commodity_code == WHEAT_WHITE)
    assert (wheat.market_year, wheat.market_year_start, wheat.market_year_end) == (
        2027,
        date(2026, 6, 1),
        date(2027, 5, 31),
    )
    assert set(result.meta.names) == {"commodity_code"}, "the release records' codes named (#85)"
    assert len(result.meta.names["commodity_code"]) == 44, "every commodity of the answer"
    assert result.meta.names["commodity_code"]["104"] == "Wheat - White"
    assert result.meta.notes == [], "the packaged list names every commodity released"


def test_get_release_dates_since_keeps_what_was_released_strictly_later(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """All 44 recorded records carry one release time: ``since`` equal to it keeps none, a
    second earlier keeps all; the vintage is the whole answer's either way
    (https://github.com/xippios/sdk-usda-esr/pull/9)."""
    route = replay_fixture(RELEASES, "all")
    whole = tasks.get_release_dates()
    same = tasks.get_release_dates(since=RELEASED)
    earlier = tasks.get_release_dates(since=A_SECOND_EARLIER)
    assert sent_urls(route) == [RELEASE_DATES], "one request, the cache's answer after it"
    assert len(whole.data) == 44
    assert whole.meta.request == {}, "since left None is left out (sdk-core ADR-0041, decision 3)"
    assert same.data == [], "a release at exactly since is not newer"
    assert same.meta.request == {"since": RELEASED}
    assert (same.meta.vintage, same.meta.published_at, same.meta.published_at_naive) == (
        RELEASED,
        datetime(2026, 10, 22, 8, 30, 42, 670000),
        True,
    ), "the whole answer's newest release, the marker to store for the next call"
    assert (same.meta.vintage, same.meta.published_at) == (
        whole.meta.vintage,
        whole.meta.published_at,
    )
    assert earlier.data == whole.data, "every record, unchanged, in upstream's order"
    assert earlier.meta.request == {"since": A_SECOND_EARLIER}
    assert earlier.meta.vintage == RELEASED
    assert len(tasks.get_release_dates(since="2026-10-22").data) == 44, "a date is its midnight"


def _no_releases(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """``api.get_data_release_info`` replaced by one that answers ``[]``, which that operation
    was never observed to answer; the list counts the calls. The empty answer is an input of
    the test, not an answer from ESR (conventions §10)."""
    calls: list[int] = []

    async def empty() -> Answer[ReleaseList]:
        calls.append(1)
        return Answer(ReleaseList([], []), datetime.now(UTC))

    monkeypatch.setattr(api, "get_data_release_info", empty)
    return calls


def test_get_release_dates_since_over_an_empty_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both markers are empty only when upstream lists nothing."""
    calls = _no_releases(monkeypatch)
    result = tasks.get_release_dates(since=RELEASED)
    assert result.data == []
    assert (result.meta.vintage, result.meta.published_at) == (None, None)
    assert result.meta.published_at_naive is False
    assert result.meta.request == {"since": RELEASED}
    assert len(calls) == 1


@pytest.mark.parametrize(
    ("printed", "time"),
    [
        ("2026-10-29T08:30:42.60", datetime(2026, 10, 29, 8, 30, 42, 600000)),
        ("2026-10-29T08:30:40.00", datetime(2026, 10, 29, 8, 30, 40)),
    ],
    ids=["fraction_ending_in_zero", "whole_second_with_a_fraction"],
)
def test_the_vintage_is_upstreams_text_as_sent_and_comes_back_through_since(
    respx_mock: respx.MockRouter, printed: str, time: datetime
) -> None:
    """``meta.vintage`` is the newest record's ``releaseTimeStamp`` exactly as upstream sent
    it, which printing the parsed time again would not give, and handed back as ``since`` it
    keeps nothing released at that time and the record released after an earlier one
    (https://github.com/xippios/sdk-usda-esr/issues/60, part 3;
    https://github.com/xippios/sdk-usda-esr/issues/69).
    NOT RECORDED: the recorded release list with wheat white's ``releaseTimeStamp`` changed in
    memory to a later time, in a form upstream was not seen to send (conventions §10, kind 4).
    """
    body = json.loads(load_fixture(fixture_path(FIXTURES, RELEASES, "all")).response.body)
    for record in body:
        if record["commodityCode"] == WHEAT_WHITE:
            record["releaseTimeStamp"] = printed
    route = respx_mock.get(RELEASE_DATES).mock(return_value=httpx.Response(200, json=body))
    result = tasks.get_release_dates()
    assert result.meta.vintage == printed, "upstream's text, not the parsed time printed again"
    assert result.meta.published_at == time
    assert not hasattr(result.data[0], "release_time_stamp_text"), "no text on the record"
    newer = tasks.get_release_dates(since=result.meta.vintage)
    assert newer.data == [], "nothing is newer than the newest release"
    assert newer.meta.vintage == printed
    (wheat,) = tasks.get_release_dates(since=RELEASED).data
    assert (wheat.commodity_code, wheat.release_time_stamp) == (WHEAT_WHITE, time)
    assert route.call_count == 1, "the cache answers the second and the third call"


def test_a_commodity_sent_twice_gives_the_vintage_of_its_newest_release(
    respx_mock: respx.MockRouter,
) -> None:
    """A commodity whose record upstream sends twice, the second copy released later: the
    vintage is the newest record's text as sent, the second copy's, and handed back as
    ``since`` it keeps nothing, where the first copy's text would keep the newer record on
    every call.
    NOT RECORDED: the recorded release list with a second record of wheat white appended in
    memory, released later and printed with a fraction ending in zero, a form upstream was not
    seen to send (conventions §10, kind 4).
    """
    body = json.loads(load_fixture(fixture_path(FIXTURES, RELEASES, "all")).response.body)
    (first,) = [record for record in body if record["commodityCode"] == WHEAT_WHITE]
    body.append({**first, "releaseTimeStamp": "2026-10-29T08:30:42.60"})
    route = respx_mock.get(RELEASE_DATES).mock(return_value=httpx.Response(200, json=body))
    result = tasks.get_release_dates()
    assert len(result.data) == 45, "both copies, unchanged, in upstream's order"
    assert result.meta.vintage == "2026-10-29T08:30:42.60", "the newer copy's text as sent"
    assert result.meta.published_at == datetime(2026, 10, 29, 8, 30, 42, 600000)
    assert tasks.get_release_dates(since=result.meta.vintage).data == []
    (newer,) = tasks.get_release_dates(since=RELEASED).data
    assert (newer.commodity_code, newer.release_time_stamp) == (
        WHEAT_WHITE,
        result.meta.published_at,
    )
    assert route.call_count == 1


@pytest.mark.parametrize(
    ("since", "reason"),
    [
        ("not a time", "it is not an ISO date and time"),
        ("", "it is not an ISO date and time"),
        ("2026-10-22T08:30:42.67+00:00", "it carries a time zone"),
        ("2026-10-22T08:30:42Z", "it carries a time zone"),
        (datetime(2026, 10, 22, 8, 30, 42), "it is not an ISO date and time"),
    ],
    ids=["not_a_time", "empty", "utc_offset", "zulu", "a_datetime"],
)
def test_since_is_refused_before_the_request(
    replay_fixture: Callable[[str, str], respx.Route], since: object, reason: str
) -> None:
    route = replay_fixture(RELEASES, "all")
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_release_dates(since=since)  # type: ignore[arg-type]
    message = str(info.value)
    assert message.startswith(
        "since must be the meta.vintage text of an earlier get_release_dates call, an ISO "
        "date and time without a time zone such as '2026-10-22T08:30:42.67'; got "
    ), "the package's own reader and words (sdk-core#473)"
    assert reason in message
    assert message.endswith(". Nothing was sent."), "a refusal before the request (§5)"
    assert sent_urls(route) == [], "refused before any request"


def _recorded_releases() -> list[DataReleaseInfo]:
    """The recorded release list parsed as the wrapper parses it, without a request."""
    body = json.loads(load_fixture(fixture_path(FIXTURES, RELEASES, "all")).response.body)
    return parse(
        list[DataReleaseInfo], body, source="usda-esr", endpoint="ESRData_GetDataReleaseInfo"
    )


def _without_wheat_white() -> ReleaseList:
    """The recorded release list without wheat white's record, as the wrapper hands it on, for
    a replaced wrapper to answer. The release list is an input of the test, not an answer from
    ESR (conventions §10)."""
    records = [r for r in _recorded_releases() if r.commodity_code != WHEAT_WHITE]
    return ReleaseList(records, [RELEASED] * len(records))


def test_get_release_dates_of_one_commodity(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """``commodity_code`` is upstream's ``commodityCode``, compared by equality after the one
    request: the lookup of a commodity's market year is an argument of its list task, where
    ``get_market_year`` was a task of its own (conventions §14). The vintage stays the whole
    answer's newest release, as with ``since``."""
    route = replay_fixture(RELEASES, "all")
    result = tasks.get_release_dates(commodity_code=WHEAT_WHITE)
    assert sent_urls(route) == [RELEASE_DATES], "one request"
    (wheat,) = result.data
    assert (
        wheat.commodity_code,
        wheat.market_year,
        wheat.market_year_start,
        wheat.market_year_end,
    ) == (104, 2027, date(2026, 6, 1), date(2027, 5, 31))
    assert wheat.release_time_stamp == datetime(2026, 10, 22, 8, 30, 42, 670000)
    assert not hasattr(wheat, "release_time_stamp_text"), "no text beside the time (#69)"
    recorded = next(r for r in _recorded_releases() if r.commodity_code == WHEAT_WHITE)
    assert wheat == recorded, "the record as upstream sent it: selected, not projected"
    assert result.meta.source == "usda-esr"
    assert result.meta.endpoint == "ESRData_GetDataReleaseInfo"
    assert result.meta.request == {"commodity_code": 104}
    assert result.meta.names == {"commodity_code": {"104": "Wheat - White"}}, "named (#85)"
    assert result.meta.vintage == RELEASED, "the newest record's text as upstream prints it"
    assert result.meta.published_at == wheat.release_time_stamp
    assert result.meta.published_at.tzinfo is None
    assert result.meta.published_at_naive is True
    assert result.meta.total is None

    (corn,) = tasks.get_release_dates(commodity_code=401).data
    assert (corn.market_year, corn.market_year_start, corn.market_year_end) == (
        2027,
        date(2026, 9, 1),
        date(2027, 8, 31),
    ), "corn runs September to August"
    (beef,) = tasks.get_release_dates(commodity_code=1701).data
    assert (beef.market_year, beef.market_year_start, beef.market_year_end) == (
        2026,
        date(2026, 1, 1),
        date(2026, 12, 31),
    ), "beef muscle cuts, the calendar year"
    assert route.call_count == 1, "the cache answers the second and the third"


def test_the_release_dates_check_a_commodity_code_before_the_request(
    respx_mock: respx.MockRouter,
) -> None:
    """respx is active with no routes mounted, so any upstream call would fail loudly."""
    with pytest.raises(UnknownCode, match=r"1001 \(Flaxseed\)"):
        tasks.get_release_dates(commodity_code=999)
    with pytest.raises(InvalidRequestError, match="is not an integer code"):
        tasks.get_release_dates(commodity_code="104")  # type: ignore[arg-type]
    assert not respx_mock.calls


def test_a_commodity_the_release_list_lacks_answers_the_empty_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A packaged code the answer lacks: upstream dropped it, and the filter keeps nothing,
    the one answer of a list task for no data (conventions §5). Here the answer lists no
    commodity at all (``_no_releases``)."""
    calls = _no_releases(monkeypatch)
    result = tasks.get_release_dates(commodity_code=WHEAT_WHITE)
    assert result.data == []
    assert result.meta.request == {"commodity_code": WHEAT_WHITE}
    assert len(calls) == 1


def test_one_commodity_dropped_from_the_release_list(monkeypatch: pytest.MonkeyPatch) -> None:
    """The recorded records without wheat white, handed on by a replaced wrapper: wheat white
    answers the empty list, every other commodity its record. The records are an input of the
    test, not an answer from ESR (conventions §10)."""

    async def without_wheat_white() -> Answer[ReleaseList]:
        return Answer(_without_wheat_white(), datetime.now(UTC))

    monkeypatch.setattr(api, "get_data_release_info", without_wheat_white)
    assert tasks.get_release_dates(commodity_code=WHEAT_WHITE).data == []
    (hrw,) = tasks.get_release_dates(commodity_code=101).data
    assert hrw.market_year == 2027


ONE_COUNTRY_1900 = "/api/esr/exports/commodityCode/104/countryCode/1220/marketYear/1900"
EVERY_COUNTRY_1900 = "/api/esr/exports/commodityCode/104/allCountries/marketYear/1900"


def no_data(country: str, path: str) -> str:
    """The note of ``get_exports``' empty answer for ESR's empty 404 of market year 1900."""
    return (
        f"ESR has no data for commodity 104, {country}, market year 1900: GET {path} answered "
        "HTTP 404 with an empty body, where a market year without exports answers HTTP 200 "
        "with an empty list."
    )


@pytest.mark.parametrize(
    ("wrapper", "country_code", "country", "path", "endpoint"),
    [
        (COUNTRY, CANADA, "country 1220", ONE_COUNTRY_1900, "ESRData_GetCountryData"),
        (ALL, None, "every country", EVERY_COUNTRY_1900, "ESRData_GetAllCountriesData"),
    ],
    ids=["one_country", "every_country"],
)
def test_a_market_year_esr_lacks_answers_the_empty_list_with_a_note(
    replay_fixture: Callable[[str, str], respx.Route],
    wrapper: str,
    country_code: int | None,
    country: str,
    path: str,
    endpoint: str,
) -> None:
    """Recorded: both forms answer market year 1900 with HTTP 404 and an empty body, to one
    country on 2026-10-25 and to every country on 2026-10-28. The list task answers the empty
    list with a note naming ESR's answer, where 0.4.0 raised ``NoDataForYear``, so that a caller
    still tells it from a year without exports, whose empty list comes without a note
    (https://github.com/xippios/sdk-usda-esr/issues/88, the maintainer's decision of
    2026-11-26; conventions §5, a list task answers no data with the empty list)."""
    route = replay_fixture(wrapper, "year_1900")
    result = tasks.get_exports(WHEAT_WHITE, 1900, country_code=country_code)
    assert result.data == []
    assert result.meta.notes == [no_data(country, path)]
    assert result.meta.source == "usda-esr"
    assert result.meta.endpoint == endpoint
    asked = {"commodity_code": 104, "market_year": 1900, "country_code": country_code}
    assert result.meta.request == {name: value for name, value in asked.items() if value}, (
        "country_code left None is left out (sdk-core ADR-0041, decision 3)"
    )
    assert (result.meta.vintage, result.meta.published_at) == (None, None)
    assert result.meta.retrieved_at.tzinfo is not None
    assert route.call_count == 1, "the one request, and no second"


@pytest.mark.anyio
async def test_a_market_year_esr_lacks_over_mcp(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """Recorded: the empty 404 of 1900 reaches an agent as an empty answer with its note, where
    0.4.0 gave the tool's error (https://github.com/xippios/sdk-usda-esr/issues/88)."""
    route = replay_fixture(COUNTRY, "year_1900")
    payload = await mcp_call(
        server,
        "usda_esr_get_exports",
        {"commodity_code": 104, "market_year": 1900, "country_code": 1220},
    )
    assert payload["data"] == []
    assert payload["meta"]["notes"] == [no_data("country 1220", ONE_COUNTRY_1900)]
    assert route.call_count == 1


NEWEST_WEEK, OLDEST_WEEK = date(2024, 8, 1), date(2023, 8, 3)
"""The newest and the oldest week ending of cottonseed 2024 as recorded, both Thursdays: 11
destinations in the newest week, 7 in the oldest, of the answer's 498 rows over 53 weeks."""


def test_week_ending_date_keeps_one_week_of_every_destination(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """Recorded: cottonseed 2024 for every country, kept to the week the caller names after
    the one request, since ESR takes no week (https://github.com/xippios/sdk-usda-esr/issues/36;
    conventions §14, sentence 4, a caller sets what upstream documents). The rows are ESR's,
    unchanged and in its order, and another week of the same answer is the cache's answer."""
    route = replay_fixture(ALL, "cottonseed_2024")
    result = tasks.get_exports(COTTONSEED, 2024, week_ending_date=NEWEST_WEEK)
    assert sent_urls(route) == [f"{EXPORTS}/1201/allCountries/marketYear/2024"]
    assert len(result.data) == 11
    assert {r.week_ending_date for r in result.data} == {NEWEST_WEEK}
    assert len({r.country_code for r in result.data}) == 11, "one row per destination"
    everything = tasks.get_exports(COTTONSEED, 2024)
    assert result.data == [r for r in everything.data if r.week_ending_date == NEWEST_WEEK]
    assert result.meta.endpoint == "ESRData_GetAllCountriesData"
    assert result.meta.request == {
        "commodity_code": 1201,
        "market_year": 2024,
        "week_ending_date": NEWEST_WEEK,
    }, "the filter applied after the request is recorded with what was sent"
    assert len(result.meta.names["country_code"]) == 11, "the destinations of the rows kept"
    assert result.meta.notes == []
    older = tasks.get_exports(COTTONSEED, 2024, week_ending_date=OLDEST_WEEK)
    assert len(older.data) == 7
    assert {r.week_ending_date for r in older.data} == {OLDEST_WEEK}
    assert route.call_count == 1, "the second and third calls are the cache's answers"


def test_week_ending_date_keeps_one_week_of_one_destination(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """Recorded: wheat white to Canada 2024, one row per week; the newest, 2024-06-06."""
    route = replay_fixture(COUNTRY, "wheat_white_canada_2024")
    week = date(2024, 6, 6)
    result = tasks.get_exports(WHEAT_WHITE, 2024, country_code=CANADA, week_ending_date=week)
    (row,) = result.data
    assert row.week_ending_date == week
    assert row == tasks.get_exports(WHEAT_WHITE, 2024, country_code=CANADA).data[-1]
    assert result.meta.request == {
        "commodity_code": 104,
        "market_year": 2024,
        "country_code": 1220,
        "week_ending_date": week,
    }
    assert route.call_count == 1


WEEK_REFUSED = (
    "week_ending_date 2024-07-31 ends no week of ESR's answer for commodity 1201, every "
    "country, market year 2024; the week ending dates of the answer nearest to it: 2024-07-25, "
    "2024-08-01. The exports were requested and no row is returned: pass one of those dates, "
    "or omit week_ending_date for every week."
)


@pytest.mark.parametrize(
    ("asked", "nearest"),
    [
        (date(2024, 7, 31), "2024-07-25, 2024-08-01"),
        (date(2024, 8, 8), "2024-07-25, 2024-08-01"),
        (date(2023, 7, 27), "2023-08-03, 2023-08-10"),
    ],
    ids=["a_wednesday", "after_the_last_week", "before_the_first_week"],
)
def test_a_date_that_ends_no_week_is_refused_naming_the_nearest(
    replay_fixture: Callable[[str, str], respx.Route], asked: date, nearest: str
) -> None:
    """Recorded: cottonseed 2024. A date that ends no week of an answer with rows is refused
    after the one request with ``InvalidRequestError``, naming the two week ending dates of
    the answer nearest to it in date order and saying what was sent (conventions §5, a
    refusal from the answer; https://github.com/xippios/sdk-usda-esr/issues/36). Where an
    empty answer would read as a week without exports, the refusal tells the date apart."""
    route = replay_fixture(ALL, "cottonseed_2024")
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_exports(COTTONSEED, 2024, week_ending_date=asked)
    assert str(info.value) == WEEK_REFUSED.replace("2024-07-31", asked.isoformat()).replace(
        "2024-07-25, 2024-08-01", nearest
    )
    assert info.value.source == "usda-esr"
    assert route.call_count == 1


def test_one_week_of_an_answer_without_rows_is_the_empty_list(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """Recorded: rye 2024's empty list and 1900's empty 404 hold no week to refuse a date
    against, so each answers the empty list as it does without the date, 1900's with its
    note (https://github.com/xippios/sdk-usda-esr/issues/36,
    https://github.com/xippios/sdk-usda-esr/issues/88)."""
    replay_fixture(ALL, "rye_2024")
    replay_fixture(ALL, "year_1900")
    rye = tasks.get_exports(RYE, 2024, week_ending_date=NEWEST_WEEK)
    assert (rye.data, rye.meta.notes) == ([], [])
    absent = tasks.get_exports(WHEAT_WHITE, 1900, week_ending_date=NEWEST_WEEK)
    assert absent.data == []
    assert absent.meta.notes == [no_data("every country", EVERY_COUNTRY_1900)]


@pytest.mark.parametrize(
    "week",
    ["2024-08-01", datetime(2024, 8, 1), 20240801],
    ids=["a_text", "a_datetime", "an_integer"],
)
def test_a_week_ending_date_that_is_no_date_is_refused_before_any_request(
    respx_mock: respx.MockRouter, week: object
) -> None:
    """respx is active with no routes mounted, so any upstream call would fail loudly. A time
    never equals ESR's dates, and a text would never match, so each is refused before the
    request, as a market year that is no integer is (conventions §5)."""
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_exports(COTTONSEED, 2024, week_ending_date=week)  # type: ignore[arg-type]
    assert str(info.value) == (
        f"week_ending_date must be a date without a time, such as 2024-08-01, got {week!r}. "
        "Nothing was sent."
    )
    assert not respx_mock.calls


@pytest.mark.anyio
async def test_week_ending_date_over_mcp(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """Recorded: cottonseed 2024 over MCP, the date as JSON text; one week of every destination
    fits the cap, and a date that ends no week is the tool's error. The argument's line under
    ``Args:`` reaches the tool's input schema (conventions §8) and names both refusals."""
    route = replay_fixture(ALL, "cottonseed_2024")
    arguments: dict[str, int | str] = {"commodity_code": 1201, "market_year": 2024}
    payload = await mcp_call(
        server, "usda_esr_get_exports", {**arguments, "week_ending_date": "2024-08-01"}
    )
    assert len(payload["data"]) == 11
    assert {row["week_ending_date"] for row in payload["data"]} == {"2024-08-01"}
    assert "note" not in payload, "one week fits the cap"
    assert payload["meta"]["request"]["week_ending_date"] == "2024-08-01"
    refused = await mcp_call_text(
        server, "usda_esr_get_exports", {**arguments, "week_ending_date": "2024-07-31"}
    )
    assert refused == f"error: InvalidRequestError: {WEEK_REFUSED}"
    assert route.call_count == 1
    tools = {tool.name: tool for tool in await server.list_tools()}
    schema = tools["usda_esr_get_exports"].input_schema["properties"]["week_ending_date"]
    assert "weekEndingDate" in schema["description"]
    line = " ".join(schema["description"].split())
    assert "is refused after it with ``InvalidRequestError``, naming the nearest" in line
    assert (
        "a date whole weeks after the newest week of the commodity's current market year, where "
        "the call reads the release list, up to the week that holds the market year's last day, "
        "with ``NotFoundError``, naming the newest week"
    ) in line, (
        "both refusals, the condition of the second, which January's window lacks, and its bound"
    )
    assert (
        "any other date after the newest week, on another weekday or past that last week, is "
        "refused with ``InvalidRequestError`` too"
    ) in line, "a date on no week ending day takes the first refusal"


def test_week_ending_date_over_http(replay_fixture: Callable[[str, str], respx.Route]) -> None:
    """Recorded: cottonseed 2024 over HTTP, the date as a query parameter; a date that ends no
    week is a 422 problem, as every ``InvalidRequestError`` is (conventions §5)."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from xippios.usda.esr.http import router

    route = replay_fixture(ALL, "cottonseed_2024")
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    params: dict[str, int | str] = {"commodity_code": 1201, "market_year": 2024}
    kept = client.get("/usda-esr/get_exports", params={**params, "week_ending_date": "2024-08-01"})
    assert kept.status_code == 200
    assert len(kept.json()["data"]) == 11
    refused = client.get(
        "/usda-esr/get_exports", params={**params, "week_ending_date": "2024-07-31"}
    )
    assert refused.status_code == 422
    assert refused.json()["title"] == "InvalidRequestError"
    assert route.call_count == 1


def test_unknown_codes_and_future_years_are_refused_before_any_request(
    respx_mock: respx.MockRouter,
) -> None:
    """respx is active with no routes mounted, so any upstream call would fail loudly. The
    recorded answers to 999, 9999 and 2099 are 200 ``[]``, which would read as no exports."""
    with pytest.raises(UnknownCode, match=r"1001 \(Flaxseed\)"):
        tasks.get_exports(999, 2024, country_code=CANADA)
    with pytest.raises(UnknownCode, match=r"9990 \(UNKNOWN\)"):
        tasks.get_exports(WHEAT_WHITE, 2024, country_code=9999)
    with pytest.raises(UnknownCode):
        tasks.get_exports(999, 2024)
    with pytest.raises(InvalidRequestError, match="answers a future one"):
        tasks.get_exports(WHEAT_WHITE, 2099, country_code=CANADA)
    with pytest.raises(InvalidRequestError, match="answers a future one"):
        tasks.get_exports(WHEAT_WHITE, latest_market_year() + 1)
    with pytest.raises(InvalidRequestError, match="four-digit year"):
        tasks.get_exports(WHEAT_WHITE, 24)
    with pytest.raises(InvalidRequestError, match="is not an integer code"):
        tasks.get_exports("104", 2024)  # type: ignore[arg-type]
    assert not respx_mock.calls


@pytest.mark.parametrize(
    ("path", "call"),
    [
        (
            "104/countryCode/1220/marketYear/2024",
            lambda: tasks.get_exports(104, 2024, country_code=1220),
        ),
        ("104/allCountries/marketYear/2024", lambda: tasks.get_exports(104, 2024)),
    ],
    ids=["one_country", "every_country"],
)
def test_the_gateways_not_found_propagates_unchanged(
    respx_mock: respx.MockRouter, path: str, call: Callable[[], object]
) -> None:
    """NOT RECORDED: api.data.gov's documented ``NOT_FOUND`` body. Only ESR's empty 404 means
    "no data for this market year"; the gateway's 404 says the route is wrong and reaches
    the caller as classify raised it.
    The body is composed from api.data.gov's documented answer (conventions §10, kind 2).
    """
    respx_mock.get(f"{EXPORTS}/{path}").mock(
        return_value=httpx.Response(
            404,
            json={"error": {"code": "NOT_FOUND", "message": "The requested URL was not found."}},
        )
    )
    with pytest.raises(NotFoundError) as info:
        call()
    assert not isinstance(info.value, NoDataForYear)
    assert str(info.value).startswith("api.data.gov has no route for GET /api/esr/exports/")
    assert "ESR has no data for commodity" not in str(info.value)


@pytest.mark.anyio
async def test_mcp_tool_call_end_to_end(replay_fixture: Callable[[str, str], respx.Route]) -> None:
    route = replay_fixture(COUNTRY, "wheat_white_canada_2024")
    payload = await mcp_call(
        server,
        "usda_esr_get_exports",
        {"commodity_code": 104, "market_year": 2024, "country_code": 1220},
    )
    assert sent_urls(route) == [f"{EXPORTS}/104/countryCode/1220/marketYear/2024"]
    assert len(payload["data"]) == 54
    assert "note" not in payload, "one country fits the default cap"
    assert payload["data"][0] == {
        "commodity_code": 104,
        "country_code": 1220,
        "weekly_exports": 0,
        "accumulated_exports": 0,
        "outstanding_sales": 311,
        "gross_new_sales": 311,
        "current_my_net_sales": 311,
        "current_my_total_commitment": 311,
        "next_my_outstanding_sales": 0,
        "next_my_net_sales": 0,
        "unit_id": 1,
        "week_ending_date": "2023-06-01",
    }
    assert all(isinstance(row["accumulated_exports"], int) for row in payload["data"]), (
        "a Decimal without fractional digits is a JSON integer (sdk-core#478)"
    )
    assert payload["meta"]["names"]["country_code"] == {"1220": "CANADA"}
    assert payload["meta"]["names"]["commodity_code"] == {"104": "Wheat - White"}
    assert payload["meta"]["endpoint"] == "ESRData_GetCountryData"
    assert payload["meta"]["request"] == {
        "commodity_code": 104,
        "market_year": 2024,
        "country_code": 1220,
    }
    assert payload["meta"]["vintage"] is None
    assert payload["meta"]["published_at"] is None
    with pytest.raises(AssertionError, match=r"UnknownCode.*1001 \(Flaxseed\)"):
        await mcp_call(server, "usda_esr_get_exports", {"commodity_code": 999, "market_year": 2024})
    assert route.call_count == 1


@pytest.mark.anyio
async def test_every_country_over_mcp_is_cut_to_its_newest_weeks_and_continues(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """Cottonseed 2024 for every country, 498 rows, over MCP: cut at the family's bounds to
    the newest 200 rows, oldest first, with a note that names the tool's filter,
    ``country_code`` (conventions §8, sdk-core ADR-0038), and the call for the next rows, older
    ones. A continuation runs the task again, which the cache answers: one request in all
    (https://github.com/xippios/sdk-usda-esr/issues/28; sdk-core ADR-0047, ADR-0061, decision
    9). The last page names its rows alone."""
    route = replay_fixture(ALL, "cottonseed_2024")
    arguments: dict[str, int] = {"commodity_code": 1201, "market_year": 2024}
    payload = await mcp_call(server, "usda_esr_get_exports", dict(arguments))
    assert len(payload["data"]) == 200, "the row bound comes first; 200 rows fit 64 KB"
    assert payload["data"][-1]["week_ending_date"] == "2024-08-01", "the newest week kept"
    assert payload["note"] == (
        "showing rows 299 to 498 of 498 (cap: 200 rows or 65536 bytes); pass country_code, "
        "e.g. 1220 (Canada), for one destination's weeks, up to 54 rows, or "
        "week_ending_date, e.g. 2024-08-01, for one week of every destination; one call "
        "sends at most 2 requests, 8 attempts with retries; continue with offset=200"
    )
    older = await mcp_call(server, "usda_esr_get_exports", {**arguments, "offset": 200})
    assert older["note"].startswith("showing rows 99 to 298 of 498 ")
    assert older["note"].endswith("; continue with offset=400")
    oldest = await mcp_call(server, "usda_esr_get_exports", {**arguments, "offset": 400})
    assert len(oldest["data"]) == 98
    assert oldest["data"][0]["week_ending_date"] == "2023-08-03"
    assert oldest["note"] == "showing rows 1 to 98 of 498", "the last page: nothing after it"
    assert route.call_count == 1, "each continuation is the cache's answer"
    assert "country_code" not in payload["meta"]["request"]
    assert payload["meta"]["vintage"] is None


@pytest.mark.anyio
async def test_release_dates_over_mcp(replay_fixture: Callable[[str, str], respx.Route]) -> None:
    replay_fixture(RELEASES, "all")
    payload = await mcp_call(server, "usda_esr_get_release_dates", {})
    assert len(payload["data"]) == 44
    assert "note" not in payload
    wheat = next(row for row in payload["data"] if row["commodity_code"] == 104)
    assert wheat == {
        "commodity_code": 104,
        "market_year_start": "2026-06-01",
        "market_year_end": "2027-05-31",
        "market_year": 2027,
        "release_time_stamp": "2026-10-22T08:30:42.670000",
    }
    assert payload["meta"]["vintage"] == "2026-10-22T08:30:42.67"
    assert payload["meta"]["published_at"] == "2026-10-22T08:30:42.670000", "no zone added"
    assert payload["meta"]["published_at_naive"] is True


@pytest.mark.anyio
async def test_release_dates_since_over_mcp(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    route = replay_fixture(RELEASES, "all")
    every = await mcp_call(server, "usda_esr_get_release_dates", {"since": A_SECOND_EARLIER})
    assert len(every["data"]) == 44
    assert every["meta"]["request"] == {"since": A_SECOND_EARLIER}, "verbatim, no credential"
    none_newer = await mcp_call(server, "usda_esr_get_release_dates", {"since": RELEASED})
    assert none_newer["data"] == []
    assert none_newer["meta"]["vintage"] == RELEASED, "the marker for the next call"
    assert none_newer["meta"]["published_at"] == "2026-10-22T08:30:42.670000"
    refused = await mcp_call_text(
        server, "usda_esr_get_release_dates", {"since": "2026-10-22T08:30:42.67+00:00"}
    )
    assert refused.startswith(
        "error: InvalidRequestError: since must be the meta.vintage text of an earlier "
        "get_release_dates call"
    )
    assert "it carries a time zone" in refused
    assert sent_urls(route) == [RELEASE_DATES], (
        "the cache answered the second; the refusal sent nothing"
    )


@pytest.mark.anyio
async def test_release_dates_of_one_commodity_over_mcp(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    route = replay_fixture(RELEASES, "all")
    payload = await mcp_call(server, "usda_esr_get_release_dates", {"commodity_code": 104})
    assert payload["data"] == [
        {
            "commodity_code": 104,
            "market_year_start": "2026-06-01",
            "market_year_end": "2027-05-31",
            "market_year": 2027,
            "release_time_stamp": "2026-10-22T08:30:42.670000",
        }
    ], "one record, the text not among its fields"
    assert "note" not in payload
    assert payload["meta"]["endpoint"] == "ESRData_GetDataReleaseInfo"
    assert payload["meta"]["request"] == {"commodity_code": 104}
    assert payload["meta"]["names"] == {"commodity_code": {"104": "Wheat - White"}}
    assert payload["meta"]["vintage"] == RELEASED
    assert payload["meta"]["published_at"] == "2026-10-22T08:30:42.670000", "no zone added"
    assert payload["meta"]["published_at_naive"] is True
    with pytest.raises(AssertionError, match=r"UnknownCode.*1001 \(Flaxseed\)"):
        await mcp_call(server, "usda_esr_get_release_dates", {"commodity_code": 999})
    assert sent_urls(route) == [RELEASE_DATES], "the unknown code sent nothing"


def test_release_dates_of_one_commodity_over_http(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from xippios.usda.esr.http import router

    route = replay_fixture(RELEASES, "all")
    app = FastAPI()
    app.include_router(router)
    http = TestClient(app)
    response = http.get("/usda-esr/get_release_dates", params={"commodity_code": 104})
    assert response.status_code == 200, response.text
    body = response.json()
    (wheat,) = body["data"]
    assert (wheat["market_year"], wheat["market_year_end"]) == (2027, "2027-05-31")
    assert (body["meta"]["vintage"], body["meta"]["published_at_naive"]) == (RELEASED, True)
    assert body["meta"]["request"] == {"commodity_code": 104}
    rejected = http.get("/usda-esr/get_release_dates", params={"commodity_code": 999})
    assert rejected.status_code == 422
    assert rejected.json()["title"] == "UnknownCode"
    assert route.call_count == 1


def test_release_dates_over_http(replay_fixture: Callable[[str, str], respx.Route]) -> None:
    """The HTTP envelope carries the naive release time with its flag, as MCP's does."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from xippios.usda.esr.http import router

    replay_fixture(RELEASES, "all")
    app = FastAPI()
    app.include_router(router)
    response = TestClient(app).get("/usda-esr/get_release_dates")
    assert response.status_code == 200, response.text
    meta = response.json()["meta"]
    assert (meta["vintage"], meta["published_at"], meta["published_at_naive"]) == (
        "2026-10-22T08:30:42.67",
        "2026-10-22T08:30:42.670000",
        True,
    )


def test_release_dates_since_over_http(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from xippios.usda.esr.http import router

    route = replay_fixture(RELEASES, "all")
    app = FastAPI()
    app.include_router(router)
    http = TestClient(app)
    response = http.get("/usda-esr/get_release_dates", params={"since": RELEASED})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["data"] == []
    assert (body["meta"]["vintage"], body["meta"]["request"]) == (RELEASED, {"since": RELEASED})
    earlier = http.get("/usda-esr/get_release_dates", params={"since": A_SECOND_EARLIER})
    assert len(earlier.json()["data"]) == 44
    refused = http.get("/usda-esr/get_release_dates", params={"since": "not a time"})
    assert refused.status_code == 422
    assert refused.json()["title"] == "InvalidRequestError"
    assert sent_urls(route) == [RELEASE_DATES], "the cache answered the second"


def test_quantities_are_json_numbers_over_http(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """``Decimal`` in Python, a JSON number on the wire, never a string (sdk-core ADR-0031,
    decision 1); and the package's refusal of an unknown code is a 422 problem."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from xippios.usda.esr.http import router

    replay_fixture(COUNTRY, "wheat_white_canada_2024")
    app = FastAPI()
    app.include_router(router)
    http = TestClient(app)
    response = http.get(
        "/usda-esr/get_exports",
        params={"commodity_code": 104, "market_year": 2024, "country_code": 1220},
    )
    assert response.status_code == 200, response.text
    rows = response.json()["data"]
    assert len(rows) == 54
    assert rows[-1]["accumulated_exports"] == 16217
    assert isinstance(rows[-1]["accumulated_exports"], int), "a whole Decimal is an integer"
    assert rows[-1]["week_ending_date"] == "2024-06-06"
    rejected = http.get(
        "/usda-esr/get_exports", params={"commodity_code": 999, "market_year": 2024}
    )
    assert rejected.status_code == 422
    assert rejected.json()["title"] == "UnknownCode"


def test_build_returns_the_tool_set_the_entry_point_serves() -> None:
    """``mcp.build()`` holds what ``tasks.py`` declares for the server: its caps and its
    instructions, ``MCP_INSTRUCTIONS``, and no option of its own (conventions §8; sdk-core
    ADR-0063, decision 7). Core's family check holds the rest of the package contract."""
    tools = esr_mcp.build()
    assert dict(tools.caps or {}) == dict(tasks.MCP_CAPS)
    assert tools.instructions == tasks.MCP_INSTRUCTIONS
    assert tools.instructions.startswith("USDA FAS Export Sales Reporting via xippios. ")
    assert (tools.add_options, tools.apply_options) == (None, None), "no options of its own"


def test_retrieved_at_is_the_answers_time_a_cache_hit_included(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """``meta.retrieved_at`` is the client's time of the answer (conventions §4): a second
    call that the cache answers carries the time its entry was stored."""
    route = replay_fixture(RELEASES, "all")
    first = tasks.get_release_dates()
    second = tasks.get_release_dates()
    assert route.call_count == 1
    assert second.meta.retrieved_at == first.meta.retrieved_at


EXPORTS_REFUSED = (
    "ESR has not released market year 2028 of commodity 104 yet: its latest released market "
    "year is 2027, the current one in ESR's release list (ESRData_GetDataReleaseInfo). The "
    "release list was read and no exports were requested. ESR answers a market year it has not "
    "released with an empty list, the same answer as a year without exports, so market year "
    "2028 is refused rather than answered as a year without exports; ask for market year 2027 "
    "or an earlier one."
)
"""Probed 2026-10-28, one keyed call, not kept: wheat white to Canada, market year 2028,
answered HTTP 200 with ``[]``, the answer of a released year without exports
(``docs/upstream/OBSERVED.md``)."""


@pytest.fixture
def in_2026(monkeypatch: pytest.MonkeyPatch) -> None:
    """The calendar year pinned to 2026, when ``get_data_release_info/all`` was recorded:
    there wheat white's current market year is 2027 and beef muscle cuts' (1701) 2026."""
    monkeypatch.setattr(tasks, "_calendar_year", lambda: 2026)


@pytest.mark.usefixtures("in_2026")
@pytest.mark.parametrize("country_code", [CANADA, None], ids=["one_country", "every_country"])
def test_get_exports_refuses_a_market_year_esr_has_not_released(
    replay_fixture: Callable[[str, str], respx.Route],
    respx_mock: respx.MockRouter,
    country_code: int | None,
) -> None:
    """2028 in 2026, past wheat white's current market year, 2027: refused naming 2027 after
    the one request of the release list, and no exports are asked for, where 0.3.0 answered
    ESR's empty list (https://github.com/xippios/sdk-usda-esr/issues/21;
    https://github.com/xippios/sdk-usda-esr/issues/60, part 2; conventions §5, no data has
    one answer per kind of task)."""
    releases = replay_fixture(RELEASES, "all")
    with pytest.raises(NotFoundError) as info:
        tasks.get_exports(WHEAT_WHITE, 2028, country_code=country_code)
    assert str(info.value) == EXPORTS_REFUSED
    assert not isinstance(info.value, (InvalidRequestError, NoDataForYear))
    assert info.value.source == "usda-esr"
    assert sent_urls(releases) == [RELEASE_DATES]
    assert len(respx_mock.calls) == 1, "no exports request"


@pytest.mark.usefixtures("in_2026")
def test_a_calendar_year_commodity_is_refused_past_this_year(
    replay_fixture: Callable[[str, str], respx.Route], respx_mock: respx.MockRouter
) -> None:
    """Beef muscle cuts (1701) run the calendar year: on the recorded list their current
    market year is 2026, so 2027 is refused naming 2026."""
    replay_fixture(RELEASES, "all")
    with pytest.raises(NotFoundError) as info:
        tasks.get_exports(1701, 2027)
    assert str(info.value).startswith(
        "ESR has not released market year 2027 of commodity 1701 yet: its latest released "
        "market year is 2026, "
    )
    assert str(info.value).endswith("ask for market year 2026 or an earlier one.")
    assert len(respx_mock.calls) == 1


@pytest.mark.usefixtures("in_2026")
def test_get_exports_reads_the_release_list_from_the_calendar_year_on(
    replay_fixture: Callable[[str, str], respx.Route], respx_mock: respx.MockRouter
) -> None:
    """2027 in 2026, wheat white's current market year: the release list first, then the
    exports, two requests, and a second call is the cache's answer to both. A market year
    named by the calendar year or a later one may not be released, so it is read; one
    before it is not (``test_get_exports_for_one_country``). The current market year names
    its release from the list that the call reads, with no request more: ``meta.vintage`` is
    wheat white's ``releaseTimeStamp`` as ESR prints it and ``meta.published_at`` that time,
    naive and flagged, since no page states its zone
    (https://github.com/xippios/sdk-usda-esr/issues/70; conventions §4; sdk-core ADR-0041,
    decision 2)."""
    releases = replay_fixture(RELEASES, "all")
    exports = replay_fixture(ALL, "wheat_white_2027")
    result = tasks.get_exports(WHEAT_WHITE, 2027)
    assert [str(call.request.url) for call in respx_mock.calls] == [
        RELEASE_DATES,
        f"{EXPORTS}/104/allCountries/marketYear/2027",
    ], "the release list first"
    assert len(result.data) == 385
    assert result.meta.endpoint == "ESRData_GetAllCountriesData"
    assert result.meta.request == {"commodity_code": 104, "market_year": 2027}
    assert result.meta.vintage == RELEASED, "wheat white's release time as ESR prints it"
    assert result.meta.published_at == datetime(2026, 10, 22, 8, 30, 42, 670000)
    assert result.meta.published_at.tzinfo is None, "no zone invented"
    assert result.meta.published_at_naive is True
    again = tasks.get_exports(WHEAT_WHITE, 2027)
    assert again.data == result.data
    assert (again.meta.vintage, again.meta.published_at) == (RELEASED, result.meta.published_at)
    assert (releases.call_count, exports.call_count) == (1, 1), "the cache's answers"


@pytest.mark.usefixtures("in_2026")
def test_a_year_that_reads_the_release_list_but_is_not_current_names_no_release(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """2026 in 2026: a market year named by the calendar year reads the release list, but
    wheat white's current market year is 2027, so ``meta.vintage`` and ``meta.published_at``
    stay empty: the release names the current market year alone, and a release time that may
    revise several market years is no release of an earlier one
    (https://github.com/xippios/sdk-usda-esr/issues/70, the maintainer's decision of
    2026-12-04; conventions §4). ``year_2099``'s recorded ``[]`` at the 2026 URL stands in for
    the exports and the test asserts only what was sent and the release, which no exports body
    sets: NOT RECORDED there (conventions §10, kind 3)."""
    releases = replay_fixture(RELEASES, "all")
    replay_fixture(COUNTRY, "year_2099", url=f"{EXPORTS}/104/countryCode/1220/marketYear/2026")
    result = tasks.get_exports(WHEAT_WHITE, 2026, country_code=CANADA)
    assert [str(call.request.url) for call in respx_mock.calls] == [
        RELEASE_DATES,
        f"{EXPORTS}/104/countryCode/1220/marketYear/2026",
    ], "the release list read, and nothing more than without the release"
    assert releases.call_count == 1
    assert (result.meta.vintage, result.meta.published_at) == (None, None)
    assert result.meta.published_at_naive is False


@pytest.mark.usefixtures("in_2026")
def test_one_country_in_the_current_market_year_names_its_release(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """Recorded 2026-12-04: wheat white to Canada in market year 2027, 26 weeks from
    2026-06-04 to 2026-11-26. In 2026 the call reads the release list first, then the one
    destination, and names wheat white's release as for every country
    (https://github.com/xippios/sdk-usda-esr/issues/70). The list was recorded before the
    exports, so its release is older than their newest week: the task names the release
    that the list states and compares no week with it."""
    replay_fixture(RELEASES, "all")
    replay_fixture(COUNTRY, "wheat_white_canada_2027")
    result = tasks.get_exports(WHEAT_WHITE, 2027, country_code=CANADA)
    assert [str(call.request.url) for call in respx_mock.calls] == [
        RELEASE_DATES,
        f"{EXPORTS}/104/countryCode/1220/marketYear/2027",
    ]
    assert len(result.data) == 26
    assert {(r.commodity_code, r.country_code, r.unit_id) for r in result.data} == {
        (104, 1220, UnitId.METRIC_TONS)
    }
    assert (result.data[0].week_ending_date, result.data[-1].week_ending_date) == (
        date(2026, 6, 4),
        date(2026, 11, 26),
    )
    assert result.meta.request == {"commodity_code": 104, "market_year": 2027, "country_code": 1220}
    assert result.meta.vintage == RELEASED
    assert result.meta.published_at == datetime(2026, 10, 22, 8, 30, 42, 670000)
    assert result.meta.published_at_naive is True


@pytest.mark.usefixtures("in_2026")
def test_an_empty_404_in_the_current_market_year_names_its_release(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """ESR's empty 404 for wheat white's current market year, 2027, in 2026: the call has read
    the release list, so its empty answer and its note carry the release as the rows would
    (https://github.com/xippios/sdk-usda-esr/issues/70; conventions §4). NOT RECORDED there:
    ``year_1900``'s recorded empty 404 of the every-country form is served at the 2027 path
    (conventions §10, kind 3)."""
    replay_fixture(RELEASES, "all")
    path = f"{EXPORTS}/104/allCountries/marketYear/2027"
    replay_fixture(ALL, "year_1900", url=path)
    result = tasks.get_exports(WHEAT_WHITE, 2027)
    assert [str(call.request.url) for call in respx_mock.calls] == [RELEASE_DATES, path]
    assert result.data == []
    assert len(result.meta.notes) == 1, "the note on ESR's empty 404"
    assert result.meta.notes[0].startswith(
        "ESR has no data for commodity 104, every country, market year 2027: GET "
    )
    assert result.meta.vintage == RELEASED
    assert result.meta.published_at == datetime(2026, 10, 22, 8, 30, 42, 670000)
    assert result.meta.published_at_naive is True


@pytest.mark.anyio
@pytest.mark.usefixtures("in_2026")
async def test_the_current_market_year_names_its_release_over_mcp(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """Over MCP the meta carries the release of wheat white's current market year beside its
    newest weeks: the text as ESR prints it, the time without a zone, and the flag."""
    replay_fixture(RELEASES, "all")
    replay_fixture(ALL, "wheat_white_2027")
    payload = await mcp_call(
        server, "usda_esr_get_exports", {"commodity_code": 104, "market_year": 2027}
    )
    assert payload["meta"]["vintage"] == RELEASED
    assert payload["meta"]["published_at"] == "2026-10-22T08:30:42.670000", "no zone added"
    assert payload["meta"]["published_at_naive"] is True


@pytest.mark.usefixtures("in_2026")
def test_the_week_s_refusal_names_the_release_list_where_the_call_read_it(
    replay_fixture: Callable[[str, str], respx.Route], respx_mock: respx.MockRouter
) -> None:
    """Recorded: 2027 in 2026 reads the release list, then the exports of wheat white for every
    country, whose weeks end from 2026-06-04 to 2026-10-15. A Wednesday among them is refused
    after both requests, and the refusal says that the list was read and the exports were
    requested, as the refusals of ``_check_released`` say the read (conventions §5, a task that
    refuses after a request words what was sent; https://github.com/xippios/sdk-usda-esr/issues/36).
    A market year before the calendar year reads no list, and its refusal names the exports
    alone (``test_a_date_that_ends_no_week_is_refused_naming_the_nearest``)."""
    replay_fixture(RELEASES, "all")
    replay_fixture(ALL, "wheat_white_2027")
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_exports(WHEAT_WHITE, 2027, week_ending_date=date(2026, 10, 14))
    assert str(info.value) == (
        "week_ending_date 2026-10-14 ends no week of ESR's answer for commodity 104, every "
        "country, market year 2027; the week ending dates of the answer nearest to it: "
        "2026-10-08, 2026-10-15. The release list was read, the exports were requested and no "
        "row is returned: pass one of those dates, or omit week_ending_date for every week."
    )
    assert [str(call.request.url) for call in respx_mock.calls] == [
        RELEASE_DATES,
        f"{EXPORTS}/104/allCountries/marketYear/2027",
    ]


WEEK_UNRELEASED = (
    "week_ending_date 2026-12-03 is after the newest week of ESR's answer for commodity 104, "
    "country 1220, market year 2027, the week ending 2026-11-26, and the release list names "
    "that market year as the commodity's current one, whose later weeks ESR has not released "
    "yet. The release list was read, the exports were requested and no row is returned: pass "
    "2026-11-26 or an earlier week ending date, or omit week_ending_date for every week."
)


@pytest.mark.usefixtures("in_2026")
def test_a_week_after_the_newest_of_the_current_market_year_is_not_found(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """Recorded 2026-12-04: wheat white to Canada in market year 2027, the current one in the
    release list, 26 weeks to 2026-11-26. The Thursday after its newest week is a week ESR has
    not released, no malformed request, so it is refused with ``NotFoundError`` naming the
    newest week (conventions §4, a period after the latest released one; sdk-core ADR-0007;
    https://github.com/xippios/sdk-usda-esr/issues/109). A Wednesday between two weeks of the
    same answer ends no week and stays ``InvalidRequestError`` naming the nearest, as a date
    after the newest week of a market year that is not the current one does
    (``test_a_date_that_ends_no_week_is_refused_naming_the_nearest``, ``after_the_last_week``).
    Each refusal comes after the list and the exports, the second call's the cache's."""
    releases = replay_fixture(RELEASES, "all")
    exports = replay_fixture(COUNTRY, "wheat_white_canada_2027")
    with pytest.raises(NotFoundError) as unreleased:
        tasks.get_exports(
            WHEAT_WHITE, 2027, country_code=CANADA, week_ending_date=date(2026, 12, 3)
        )
    assert str(unreleased.value) == WEEK_UNRELEASED
    assert unreleased.value.source == "usda-esr"
    with pytest.raises(InvalidRequestError) as between:
        tasks.get_exports(
            WHEAT_WHITE, 2027, country_code=CANADA, week_ending_date=date(2026, 11, 25)
        )
    assert str(between.value) == (
        "week_ending_date 2026-11-25 ends no week of ESR's answer for commodity 104, country "
        "1220, market year 2027; the week ending dates of the answer nearest to it: 2026-11-19, "
        "2026-11-26. The release list was read, the exports were requested and no row is "
        "returned: pass one of those dates, or omit week_ending_date for every week."
    )
    assert (releases.call_count, exports.call_count) == (1, 1)


@pytest.mark.usefixtures("in_2026")
def test_a_week_past_the_current_market_year_s_end_is_malformed(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """Recorded 2026-12-04: wheat white to Canada in market year 2027, 26 weeks to 2026-11-26,
    and the recorded release list, whose record ends that market year on Monday 2027-05-31.
    ESR's weeks end on the answer's Thursdays, so the last week the market year can hold is the
    week ending 2027-06-03, which holds that day: up to it a Thursday is a week ESR has not
    released and keeps ``NotFoundError`` naming the newest week (``WEEK_UNRELEASED``). A date
    after it,
    the next Thursday or one in 2030, is no week of market year 2027, which ESR will never
    release in it, so it is refused with ``InvalidRequestError`` naming the answer's nearest
    week ending dates, as a date after the last week of an earlier market year is
    (https://github.com/xippios/sdk-usda-esr/issues/113; conventions §4, ``InvalidRequestError``
    stays for a malformed request; sdk-core ADR-0007). Each refusal comes after the list and
    the exports, the later calls' the cache's."""
    releases = replay_fixture(RELEASES, "all")
    exports = replay_fixture(COUNTRY, "wheat_white_canada_2027")
    with pytest.raises(NotFoundError) as last:
        tasks.get_exports(WHEAT_WHITE, 2027, country_code=CANADA, week_ending_date=date(2027, 6, 3))
    assert str(last.value) == WEEK_UNRELEASED.replace("2026-12-03", "2027-06-03")
    for asked in (date(2027, 6, 10), date(2030, 1, 3)):
        with pytest.raises(InvalidRequestError) as past:
            tasks.get_exports(WHEAT_WHITE, 2027, country_code=CANADA, week_ending_date=asked)
        assert str(past.value) == (
            f"week_ending_date {asked.isoformat()} ends no week of ESR's answer for commodity "
            "104, country 1220, market year 2027; the week ending dates of the answer nearest to "
            "it: 2026-11-19, 2026-11-26. The release list was read, the exports were requested "
            "and no row is returned: pass one of those dates, or omit week_ending_date for every "
            "week."
        )
        assert past.value.source == "usda-esr"
    assert (releases.call_count, exports.call_count) == (1, 1)


@pytest.mark.usefixtures("in_2026")
@pytest.mark.parametrize(
    "asked",
    [date(2026, 11, 27), date(2027, 5, 31)],
    ids=["the_friday_after_the_newest_week", "the_market_year_s_last_day"],
)
def test_a_date_on_no_week_ending_day_after_the_newest_week_is_malformed(
    replay_fixture: Callable[[str, str], respx.Route], asked: date
) -> None:
    """Recorded 2026-12-04: wheat white to Canada in market year 2027, 26 weeks to Thursday
    2026-11-26, and the recorded release list, whose record ends that market year on Monday
    2027-05-31. ESR's weeks end seven days apart, so a date that is no whole number of weeks
    after the newest, the next day or the market year's last day, ends no week ESR will ever
    release: it is refused with ``InvalidRequestError`` naming the answer's nearest week ending
    dates, as a Wednesday between two weeks of the answer is, and never as a week not yet
    released (https://github.com/xippios/sdk-usda-esr/issues/113; conventions §4,
    ``InvalidRequestError`` stays for a malformed request; sdk-core ADR-0007)."""
    replay_fixture(RELEASES, "all")
    replay_fixture(COUNTRY, "wheat_white_canada_2027")
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_exports(WHEAT_WHITE, 2027, country_code=CANADA, week_ending_date=asked)
    assert str(info.value) == (
        f"week_ending_date {asked.isoformat()} ends no week of ESR's answer for commodity 104, "
        "country 1220, market year 2027; the week ending dates of the answer nearest to it: "
        "2026-11-19, 2026-11-26. The release list was read, the exports were requested and no "
        "row is returned: pass one of those dates, or omit week_ending_date for every week."
    )


@pytest.mark.anyio
@pytest.mark.usefixtures("in_2026")
@pytest.mark.parametrize("first", ["release_list", "rows"])
async def test_retrieved_at_is_the_oldest_answer_where_the_list_names_the_release(
    replay_fixture: ReplayFixture, first: str
) -> None:
    """Recorded: the release list and wheat white to Canada in market year 2027, its current
    one. Where the list names the release, the meta takes it from the list, which core's cache
    can hold up to 300 s longer than the rows, so ``meta.retrieved_at`` is the oldest of the
    two answers' times, as for any task that assembles several (conventions §4;
    https://github.com/xippios/sdk-core/issues/479;
    https://github.com/xippios/sdk-usda-esr/issues/108). One answer is read before the task,
    so that the cache holds it from the older time, and each time is read back from the
    cache after it."""
    replay_fixture(RELEASES, "all")
    replay_fixture(COUNTRY, "wheat_white_canada_2027")
    if first == "release_list":
        await api.get_data_release_info()
    else:
        await api.get_country_data(WHEAT_WHITE, CANADA, 2027)
    result = await tasks.get_exports_async(WHEAT_WHITE, 2027, country_code=CANADA)
    listed = (await api.get_data_release_info()).retrieved_at
    rows = (await api.get_country_data(WHEAT_WHITE, CANADA, 2027)).retrieved_at
    assert result.meta.vintage == RELEASED
    assert result.meta.retrieved_at == min(listed, rows)
    assert result.meta.retrieved_at == (listed if first == "release_list" else rows)


@pytest.mark.anyio
@pytest.mark.usefixtures("in_2026")
async def test_an_empty_404_in_the_current_market_year_takes_the_list_s_time(
    replay_fixture: ReplayFixture,
) -> None:
    """ESR's empty 404 for wheat white's current market year, 2027, carries no time of its
    own, and the answer names its release from the list, so ``meta.retrieved_at`` is the
    list's time, where it was the time the task answered
    (https://github.com/xippios/sdk-usda-esr/issues/108; conventions §4). NOT RECORDED there:
    ``year_1900``'s recorded empty 404 of the every-country form is served at the 2027 path
    (conventions §10, kind 3)."""
    replay_fixture(RELEASES, "all")
    replay_fixture(ALL, "year_1900", url=f"{EXPORTS}/104/allCountries/marketYear/2027")
    listed = (await api.get_data_release_info()).retrieved_at
    result = await tasks.get_exports_async(WHEAT_WHITE, 2027)
    assert result.data == []
    assert result.meta.vintage == RELEASED
    assert result.meta.retrieved_at == listed


@pytest.mark.anyio
@pytest.mark.usefixtures("in_2026")
async def test_a_year_whose_answer_names_no_release_keeps_the_rows_time(
    replay_fixture: ReplayFixture,
) -> None:
    """2026 in 2026 reads the release list, which names 2027 as wheat white's current market
    year, so the answer names no release and takes nothing from the list: ``meta.retrieved_at``
    is the rows' time, though the list was read before them
    (https://github.com/xippios/sdk-usda-esr/issues/108). ``year_2099``'s recorded ``[]`` at
    the 2026 URL stands in for the exports and the test asserts only the times, which no body
    sets: NOT RECORDED there (conventions §10, kind 3)."""
    replay_fixture(RELEASES, "all")
    replay_fixture(COUNTRY, "year_2099", url=f"{EXPORTS}/104/countryCode/1220/marketYear/2026")
    await api.get_data_release_info()
    result = await tasks.get_exports_async(WHEAT_WHITE, 2026, country_code=CANADA)
    rows = (await api.get_country_data(WHEAT_WHITE, CANADA, 2026)).retrieved_at
    assert result.meta.vintage is None
    assert result.meta.retrieved_at == rows


@pytest.mark.usefixtures("in_2026")
def test_get_exports_of_a_commodity_the_release_list_lacks(
    monkeypatch: pytest.MonkeyPatch, respx_mock: respx.MockRouter
) -> None:
    """The recorded release list without wheat white, handed on by a replaced wrapper: a market
    year from the calendar year on cannot be told released, so it is refused, as the weekly
    series refuses its range, before any exports request, and the refusal says what was sent,
    as the refusal of an unreleased year does (conventions §5; sdk-core ADR-0054, amendment
    2026-11-22; https://github.com/xippios/sdk-usda-esr/issues/84). The release list is an
    input of the test, not an answer from ESR (conventions §10)."""

    async def without_wheat_white() -> Answer[ReleaseList]:
        return Answer(_without_wheat_white(), datetime.now(UTC))

    monkeypatch.setattr(api, "get_data_release_info", without_wheat_white)
    with pytest.raises(NotFoundError) as info:
        tasks.get_exports(WHEAT_WHITE, 2027, country_code=CANADA)
    assert str(info.value) == (
        "ESR lists no market year for commodity 104: GET /api/esr/datareleasedates "
        "(ESRData_GetDataReleaseInfo) answered without a record for it, although the packaged "
        "commodities list names it. The release list was read and no exports were requested."
    )
    assert not respx_mock.calls, "no exports request"


@pytest.mark.anyio
@pytest.mark.usefixtures("in_2026")
async def test_an_unreleased_market_year_of_the_exports_over_mcp(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    releases = replay_fixture(RELEASES, "all")
    refused = await mcp_call_text(
        server, "usda_esr_get_exports", {"commodity_code": 104, "market_year": 2028}
    )
    assert refused == f"error: NotFoundError: {EXPORTS_REFUSED}"
    assert sent_urls(releases) == [RELEASE_DATES]


@pytest.mark.usefixtures("in_2026")
def test_an_unreleased_market_year_of_the_exports_over_http(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from xippios.usda.esr.http import router

    replay_fixture(RELEASES, "all")
    app = FastAPI()
    app.include_router(router)
    refused = TestClient(app).get(
        "/usda-esr/get_exports",
        params={"commodity_code": 104, "market_year": 2028, "country_code": 1220},
    )
    assert refused.status_code == 404, "NotFoundError is a 404 problem"
    assert refused.json()["title"] == "NotFoundError"
    assert "its latest released market year is 2027" in refused.text


@pytest.mark.anyio
async def test_the_exports_tool_states_its_refusal_and_its_requests() -> None:
    """The description an agent reads, the task's docstring, says that an unreleased market
    year is refused, where it said that an empty list may be one, that a market year ESR holds
    no data for answers the empty list with a note, where it said that it raises, and states
    the most that one call sends, retries counted: the release list and the exports, each up
    to four attempts (conventions §8; sdk-core ADR-0061, decision 8;
    https://github.com/xippios/sdk-usda-esr/issues/88). It says when the meta names a release:
    where the call reads the release list and the list names the market year asked as the
    commodity's current one, and not in January's window, when a calendar-year commodity's
    current market year comes before the calendar year and reads no list
    (https://github.com/xippios/sdk-usda-esr/issues/70), and why both stay empty otherwise:
    the rows state no release, and the list's time, the commodity's last release, may be
    another market year's, which conventions §4 ask the docstring to say
    (https://github.com/xippios/sdk-usda-esr/issues/107). The reason takes the place of two
    sentences that moved to the lines of their arguments under ``Args:``, which reach the
    tool's input schema: that codes and the year are checked before any request, and the
    size of an answer for every country and for one. The cap's note states the requests too
    and names both filters, ``country_code`` and ``week_ending_date``
    (https://github.com/xippios/sdk-usda-esr/issues/36). The family's test holds the
    description under 1,000 characters."""
    tools = {tool.name: tool for tool in await server.list_tools()}
    description = " ".join((tools["usda_esr_get_exports"].description or "").split())
    assert "has not released" in description
    assert "NotFoundError" in description
    assert "which it answers alike" not in description
    assert "(1900) answers the empty list with a note" in description
    assert "(1900) raises" not in description
    assert "at most 2 requests, 8 attempts with retries" in description
    assert description.endswith(
        "Where the list is read and names ``market_year`` as current, ``meta.vintage`` is its "
        "release time as ESR prints it and ``meta.published_at`` that time without a zone; "
        "otherwise both stay empty, since the rows state no release and the list's time may be "
        "another market year's."
    ), "when the release is named, how, and why not otherwise (sdk-usda-esr#70, #107; §4)"
    schema = tools["usda_esr_get_exports"].input_schema["properties"]
    lines = {name: " ".join(schema[name]["description"].split()) for name in schema}
    assert "is refused before any request, naming the closest codes" in lines["commodity_code"]
    assert "checked before any request" in lines["market_year"]
    assert "is refused before any request, naming the closest codes" in lines["country_code"]
    assert (
        "over 1,000 rows for some commodities, where one country is up to 54"
        in (lines["country_code"])
    )
    note = tasks.MCP_CAPS["get_exports"].note
    assert note is not None
    assert "pass country_code, " in note
    assert ", or week_ending_date, e.g. 2024-08-01, " in note
    assert note.endswith("; one call sends at most 2 requests, 8 attempts with retries")
