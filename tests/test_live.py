"""Live smoke tests: skipped unless XIPPIOS_LIVE_TESTS=1 (conventions §10).

Each task that sends a request has a live smoke test: ``get_exports`` for wheat white to Canada
and for soybeans to Mexico, market year 2024, for wheat white to Canada in its current market
year as ``get_release_dates`` names it, and for wheat white to every country in 2024;
``get_release_dates`` whole, with ``since`` and for wheat white by ``commodity_code``; and
``get_weekly_series`` for wheat white to Canada, market years 2023 to 2024, one call per market
year, and no release-list call, since the range ends before the current calendar year, and over
the current market year and the one before it, after the release list
(https://github.com/xippios/sdk-usda-esr/issues/25). Wheat white's market year begins in June
and is named by the year it ends in, so its current one never comes before the calendar year:
its call reads the release list and names the release in ``meta.vintage``, and a past market
year names none (https://github.com/xippios/sdk-usda-esr/issues/70).
The field names of one answer of each of the seven operations, read back from the response
cache, are compared with those its model reads, and a field that ESR adds fails the run, named
without a value (https://github.com/xippios/sdk-usda-esr/issues/71). The four list tasks,
``list_commodities``, ``list_countries``, ``list_regions`` and ``list_units_of_measure``,
answer from the packaged lists and send no request, so no live test calls them: their data is
held against upstream by core's nightly comparison of the packaged lists, which fetches each
list of ``LIVE_LISTS`` through its wrapper, one keyed call each (sdk-core ADR-0055), the signal
to run ``/refresh-reference-data``. The codes are taken from the packaged lists by their
upstream names, so a renamed or recoded commodity or country fails here first.

The run makes 26 calls and sends 11 requests: the four packaged lists, the release list and six
exports answers, of wheat white to Canada in 2023, 2024, the current market year and the one
before it, of soybeans to Mexico in 2024 and of wheat white to every country in 2024. Core's
response cache answers the 15 other calls within its lifetime of 300 s (``_client.py``): the
release list read by ``since``, by ``commodity_code``, by the two tests of the current market
year and by their tasks, the series' 2024 and its current market year, and the seven reads of
the field check. With core's four attempts for each request the run makes at most 44 attempts,
and at most 104 if it outlasts the cache's lifetime and every call is sent. Core's testing
plugin prints the run's requests as ``requests sent by the live run: <n>``, the count in the log
of ``live.yml`` that ``/release-prep`` cites.
"""

from collections.abc import Callable
from datetime import date, datetime, timedelta

import pytest
from xippios.core import PackagedList, UpstreamModel
from xippios.core.testing.live import *  # noqa: F403
from xippios.usda.fas import Gateway

from xippios.usda.esr import api, tasks
from xippios.usda.esr._client import client
from xippios.usda.esr.enums import UnitId
from xippios.usda.esr.models import (
    Commodity,
    CommodityData,
    Country,
    DataReleaseInfo,
    Region,
    UnitOfMeasure,
)
from xippios.usda.esr.params import COMMODITIES, COUNTRIES, PACKAGE, REGIONS, UNITS

pytestmark = [pytest.mark.live, pytest.mark.anyio]


LIVE_LISTS = {  # each packaged list compared, by its file reference/<name>.json
    "commodities": (COMMODITIES, api.get_commodities),
    "countries": (COUNTRIES, api.get_countries),
    "regions": (REGIONS, api.get_regions),
    "unitsOfMeasure": (UNITS, api.get_units_of_measure),
}
NO_LIVE_LIST: dict[str, str] = {}  # every packaged list is compared


def _code(list_name: str, code_field: str, name_field: str, name: str) -> int:
    """The packaged code whose upstream name, stripped of padding, is ``name``."""
    packaged = PackagedList.load(PACKAGE, list_name)
    codes = {str(r[name_field]).strip(): int(r[code_field]) for r in packaged.records}
    return codes[name]


WHEAT_WHITE = _code("commodities", "commodityCode", "commodityName", "Wheat - White")
SOYBEANS = _code("commodities", "commodityCode", "commodityName", "Soybeans")
CANADA = _code("countries", "countryCode", "countryDescription", "CANADA")
MEXICO = _code("countries", "countryCode", "countryDescription", "MEXICO")


async def test_get_exports_for_one_country_live() -> None:
    result = await tasks.get_exports_async(WHEAT_WHITE, 2024, country_code=CANADA)
    assert result.data
    assert {(r.commodity_code, r.country_code) for r in result.data} == {(WHEAT_WHITE, CANADA)}
    assert {r.unit_id for r in result.data} == {UnitId.METRIC_TONS}
    weeks = [r.week_ending_date for r in result.data]
    assert date(2023, 5, 25) < min(weeks), "wheat's market year 2024 starts in June 2023"
    assert max(weeks) < date(2024, 6, 14), "and ends in May 2024; its last week ends in June"
    assert result.meta.vintage is None, "ESR states no release for the records answered"
    assert result.meta.published_at is None
    snapshot = Gateway.policy.snapshot()
    assert snapshot is not None
    assert snapshot.limit == 1000


async def test_get_exports_soybeans_live() -> None:
    result = await tasks.get_exports_async(SOYBEANS, 2024, country_code=MEXICO)
    assert result.data
    assert {(r.commodity_code, r.country_code) for r in result.data} == {(SOYBEANS, MEXICO)}
    weeks = [r.week_ending_date for r in result.data]
    assert date(2023, 8, 25) < min(weeks), "soybeans' market year 2024 starts in September 2023"
    assert max(weeks) < date(2024, 9, 14), "and ends in August 2024"
    assert result.meta.endpoint == "ESRData_GetCountryData"
    assert result.meta.vintage is None


async def test_get_release_dates_live() -> None:
    result = await tasks.get_release_dates_async()
    by_code = {r.commodity_code: r for r in result.data}
    assert WHEAT_WHITE in by_code
    assert SOYBEANS in by_code
    wheat = by_code[WHEAT_WHITE]
    assert wheat.market_year == wheat.market_year_end.year, "named by its end year"
    assert (wheat.market_year_start.month, wheat.market_year_end.month) == (6, 5)
    assert all(r.release_time_stamp.tzinfo is None for r in result.data)
    latest = max(result.data, key=lambda r: r.release_time_stamp)
    assert result.meta.vintage is not None
    assert datetime.fromisoformat(result.meta.vintage) == latest.release_time_stamp, (
        "upstream's text of the newest release"
    )
    assert result.meta.published_at == latest.release_time_stamp, "naive, as upstream gives it"
    assert result.meta.published_at_naive is True


async def test_get_release_dates_since_live() -> None:
    since = "2000-01-01T00:00:00"
    result = await tasks.get_release_dates_async(since=since)
    assert result.data
    assert all(r.release_time_stamp > datetime.fromisoformat(since) for r in result.data), (
        "every record released after since"
    )
    assert result.meta.request == {"since": since}
    latest = max(result.data, key=lambda r: r.release_time_stamp)
    assert result.meta.vintage is not None
    assert datetime.fromisoformat(result.meta.vintage) == latest.release_time_stamp


async def test_get_release_dates_of_one_commodity_live() -> None:
    result = await tasks.get_release_dates_async(commodity_code=WHEAT_WHITE)
    (year,) = result.data
    assert year.commodity_code == WHEAT_WHITE
    assert year.market_year >= 2027, "wheat's 2027 began on 2026-06-01"
    assert year.market_year_start < year.market_year_end
    assert year.market_year == year.market_year_end.year, "named by its end year"
    assert year.release_time_stamp.tzinfo is None, "one parsed field, no text beside it"
    assert result.meta.request == {"commodity_code": WHEAT_WHITE}
    assert result.meta.published_at_naive is True


async def test_get_weekly_series_live() -> None:
    result = await tasks.get_weekly_series_async(
        WHEAT_WHITE, CANADA, start_year=2023, end_year=2024
    )
    weeks = [r.week_ending_date for r in result.data]
    assert weeks
    assert weeks == sorted(weeks), "oldest first"
    assert date(2022, 5, 25) < weeks[0], "wheat's market year 2023 starts in June 2022"
    assert weeks[0] < date(2023, 5, 25) < weeks[-1], "weeks of both market years"
    assert weeks[-1] < date(2024, 6, 14), "2024 ends in May 2024; its last week ends in June"
    assert len(weeks) - len(set(weeks)) <= 1, "one row per week, but the one 2023 and 2024 share"
    assert {(r.commodity_code, r.country_code) for r in result.data} == {(WHEAT_WHITE, CANADA)}
    assert result.meta.endpoint == "ESRData_GetCountryData"
    assert result.meta.request == {
        "commodity_code": WHEAT_WHITE,
        "country_code": CANADA,
        "start_year": 2023,
        "end_year": 2024,
    }
    assert result.meta.vintage is None
    (note,) = result.meta.notes
    assert note.startswith("Market years in the order of the rows: 2023 with "), "both years"
    assert ", 2024 with " in note
    assert result.meta.published_at is None


async def test_get_exports_in_the_current_market_year_live() -> None:
    """Wheat white to Canada in its current market year, as ``get_release_dates`` names it: the
    task reads the release list, which the cache answers, and names that year's release. The
    rows are not counted, since a market year that has just begun may hold none yet."""
    (wheat,) = (await tasks.get_release_dates_async(commodity_code=WHEAT_WHITE)).data
    result = await tasks.get_exports_async(WHEAT_WHITE, wheat.market_year, country_code=CANADA)
    assert {(r.commodity_code, r.country_code) for r in result.data} <= {(WHEAT_WHITE, CANADA)}
    assert {r.unit_id for r in result.data} <= {UnitId.METRIC_TONS}
    first = wheat.market_year_start - timedelta(days=6)
    last = wheat.market_year_end + timedelta(days=6)
    assert all(first <= r.week_ending_date <= last for r in result.data), "weeks of that year"
    assert result.meta.vintage is not None
    assert datetime.fromisoformat(result.meta.vintage) == wheat.release_time_stamp, (
        "wheat white's release time as ESR prints it"
    )
    assert result.meta.published_at == wheat.release_time_stamp
    assert result.meta.published_at_naive is True


async def test_get_weekly_series_ending_in_the_current_market_year_live() -> None:
    """Wheat white to Canada over its current market year and the one before it: the release
    list first, which the cache answers, and the release of the current market year."""
    (wheat,) = (await tasks.get_release_dates_async(commodity_code=WHEAT_WHITE)).data
    current = wheat.market_year
    result = await tasks.get_weekly_series_async(
        WHEAT_WHITE, CANADA, start_year=current - 1, end_year=current
    )
    weeks = [r.week_ending_date for r in result.data]
    assert weeks, "the market year before the current one is whole"
    assert weeks == sorted(weeks), "oldest first"
    assert {(r.commodity_code, r.country_code) for r in result.data} == {(WHEAT_WHITE, CANADA)}
    (note,) = result.meta.notes
    assert note.startswith(f"Market years in the order of the rows: {current - 1} with ")
    assert f", {current} with " in note, "the current market year answered, with or without rows"
    assert result.meta.vintage is not None
    assert datetime.fromisoformat(result.meta.vintage) == wheat.release_time_stamp
    assert result.meta.published_at == wheat.release_time_stamp
    assert result.meta.published_at_naive is True


async def test_get_exports_for_every_country_live() -> None:
    """Wheat white to every country in market year 2024: one row per destination and week,
    Canada among them, and no release, since 2024 is no current market year."""
    result = await tasks.get_exports_async(WHEAT_WHITE, 2024)
    assert result.meta.endpoint == "ESRData_GetAllCountriesData"
    assert result.meta.request == {"commodity_code": WHEAT_WHITE, "market_year": 2024}
    destinations = {r.country_code for r in result.data}
    assert CANADA in destinations
    assert len(destinations) > 1, "every destination, not one"
    assert {r.commodity_code for r in result.data} == {WHEAT_WHITE}
    assert {r.unit_id for r in result.data} == {UnitId.METRIC_TONS}
    weeks = [r.week_ending_date for r in result.data]
    assert date(2023, 5, 25) < min(weeks), "wheat's market year 2024 starts in June 2023"
    assert max(weeks) < date(2024, 6, 14), "and ends in May 2024; its last week ends in June"
    assert (result.meta.vintage, result.meta.published_at) == (None, None)


EXPORTS = "/api/esr/exports/commodityCode"
FIELDS: dict[str, tuple[str, type[UpstreamModel]]] = {
    "ESRData_GetCommodities": ("/api/esr/commodities", Commodity),
    "ESRData_GetCountries": ("/api/esr/countries", Country),
    "ESRData_GetRegions": ("/api/esr/regions", Region),
    "ESRData_GetUnitsOfMeasure": ("/api/esr/unitsOfMeasure", UnitOfMeasure),
    "ESRData_GetDataReleaseInfo": ("/api/esr/datareleasedates", DataReleaseInfo),
    "ESRData_GetCountryData": (
        f"{EXPORTS}/{WHEAT_WHITE}/countryCode/{CANADA}/marketYear/2024",
        CommodityData,
    ),
    "ESRData_GetAllCountriesData": (
        f"{EXPORTS}/{WHEAT_WHITE}/allCountries/marketYear/2024",
        CommodityData,
    ),
}
"""Each of the seven operations, the path of one answer that a test above reads, and the model
that reads its records."""


@pytest.mark.parametrize("operation", FIELDS)
async def test_esr_sends_no_field_its_model_lacks_live(
    operation: str, assert_fields_read: Callable[[type[UpstreamModel], object, str], None]
) -> None:
    """One answer of the operation, read again as decoded from the response cache, so it sends
    nothing within the cache's lifetime: each field name of its records is one that the model
    reads, and a field that ESR adds fails, named, never its value
    (https://github.com/xippios/sdk-usda-esr/issues/71)."""
    path, model = FIELDS[operation]
    answer = await client.get_answer(path)
    assert_fields_read(model, answer.payload, operation)
