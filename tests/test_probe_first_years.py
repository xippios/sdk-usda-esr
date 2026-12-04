"""``scripts/probe_first_years.py`` offline: its limit, its bisection, its run and its stops.

The script finds the first market year with records for one commodity of each month in which
ESR's market years start (https://github.com/xippios/sdk-usda-esr/issues/22). These tests send
nothing upstream: the run is answered from memory by three recordings of the every-country form,
served at the years each test chooses.
"""

import hashlib
import importlib.util
import json
import re
import sys
from datetime import date
from pathlib import Path
from types import ModuleType

import httpx
import pytest
import respx
from xippios.core.testing import FixtureResponse, fixture_path, load_fixture

from xippios.usda.esr._client import BASE_URL
from xippios.usda.esr._version import __version__
from xippios.usda.esr.params import COMMODITIES

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "probe_first_years.py"
FIXTURES = ROOT / "tests" / "fixtures"
ALL = "get_all_countries_data"
EXPORTS = f"{BASE_URL}/api/esr/exports/commodityCode"
ESR_CLIENT = f"xippios-usda-esr/{__version__} (+https://github.com/xippios)"
"""The User-Agent of this package's client, in core's one format (conventions §6)."""
MONTHS = {1: "January", 6: "June", 8: "August", 9: "September", 10: "October"}
"""The months in which a market year of the release list starts, by number."""


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("probe_first_years", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["probe_first_years"] = module
    spec.loader.exec_module(module)
    return module


probe = load_script()


def test_a_run_sends_at_most_forty_requests() -> None:
    """Market year 2024 and at most seven years of a bisection for each of the five groups:
    40 requests, each sent once by core's ``send_once``, so 40 attempts."""
    assert (probe.LOW, probe.HIGH) == (1900, 2024)
    assert probe.STEPS == 7, (
        "the 124 years from 1901 to 2024 are more than 2**6 and fewer than 2**7"
    )
    assert 2 ** (probe.STEPS - 1) < probe.HIGH - probe.LOW <= 2**probe.STEPS
    assert probe.LIMIT == len(probe.GROUPS) * (1 + probe.STEPS) == 40
    assert [group.code for group in probe.GROUPS] == [104, 1404, 401, 901, 1601]
    assert all(COMMODITIES.name_of(group.code) for group in probe.GROUPS), "each is packaged"


def test_each_group_is_one_month_in_which_market_years_start() -> None:
    """The release list recorded on 2026-10-25 starts each commodity's market year in the month
    its group names, and every month in which a market year starts has its group."""
    recorded = load_fixture(fixture_path(FIXTURES, "get_data_release_info", "all")).response
    starts = {
        row["commodityCode"]: MONTHS[date.fromisoformat(row["marketYearStart"][:10]).month]
        for row in json.loads(recorded.body or "")
    }
    assert {group.code: starts[group.code] for group in probe.GROUPS} == {
        group.code: group.starts for group in probe.GROUPS
    }
    assert {group.starts for group in probe.GROUPS} == set(starts.values())


# The bisection, on years whose outcomes the test chooses.


@pytest.mark.parametrize("first", range(1901, 2025))
def test_the_bisection_finds_the_first_year_with_records_in_seven_reads(first: int) -> None:
    """Wherever the records begin between 1901 and 2024, at most seven reads, each of another
    year, name the first year with records and the last year without, which is the lower end,
    never read, where the records begin in 1901.

    Each outcome is an input of the test, not an answer from USDA FAS ESR.
    """
    asked: list[int] = []

    def read(year: int) -> object:
        asked.append(year)
        return probe.Outcome(1 if year >= first else 0, f"read {year}")

    last, before, found, after = probe.bisect(read, probe.Outcome(1, "read 2024"))
    assert (last, found) == (first - 1, first)
    assert len(asked) <= probe.STEPS
    assert len(set(asked)) == len(asked)
    assert probe.LOW not in asked
    assert probe.HIGH not in asked, "2024 is read before the bisection, once"
    assert after.answer == f"read {first}"
    assert before is None if first == 1901 else before.answer == f"read {first - 1}"


# The run, answered from memory.


def recorded(case: str) -> FixtureResponse:
    """One recorded answer of the every-country form."""
    return load_fixture(fixture_path(FIXTURES, ALL, case)).response


RECORDS = recorded("cottonseed_2024")
"""498 records of cottonseed in market year 2024, its first week ending 2023-08-03."""
EMPTY = recorded("rye_2024")
"""Rye in market year 2024: HTTP 200 with ``[]``."""
NO_DATA = recorded("year_1900")
"""Market year 1900: HTTP 404 with an empty body."""

BEGINS = {
    104: (1976, 1991),
    1404: (1900, 1901),
    401: (2000, 2024),
    901: (1900, 2100),
    1601: (1990, 1990),
}
"""For each code, the first year that the test answers with ``[]`` rather than the empty 404,
and the first it answers with records: wheat white's records begin in 1991 after years of
``[]``, cotton's in 1901, corn's in 2024, soybean cake's after 2024 and cattle hides' in 1990,
where the empty 404 answers 1989. The years are inputs of the test, not answers from USDA FAS
ESR."""


class Upstream:
    """ESR's every-country form answered from memory, every request it received in order.

    NOT RECORDED at these years and codes: each request is answered with one of three recordings
    of ``ESRData_GetAllCountriesData``, cottonseed's 498 records of 2024, rye's ``[]`` of 2024
    or the empty 404 of 1900, by the years of ``BEGINS``: upstream answers alike within the
    operation a year with records, a year without exports and a year it holds no data for
    (conventions §10, kind 3).
    """

    def __init__(self, router: respx.MockRouter) -> None:
        self.sent: list[str] = []
        self.fails: tuple[int, int] | None = None
        router.get(url__startswith=EXPORTS).mock(side_effect=self.answer)

    def answer(self, request: httpx.Request) -> httpx.Response:
        """The answer to ``request``, by its code and year (conventions §10, kind 3)."""
        self.sent.append(str(request.url))
        found = re.fullmatch(
            r".*/commodityCode/(\d+)/allCountries/marketYear/(\d+)", str(request.url)
        )
        assert found is not None
        code, year = int(found.group(1)), int(found.group(2))
        if (code, year) == self.fails:
            # NOT RECORDED: the recorded empty 404 of 1900 served at 503, a form upstream was not
            # seen to send for a market year (conventions §10, kind 4).
            return httpx.Response(503, headers=NO_DATA.headers, content=NO_DATA.content)
        data, records = BEGINS[code]
        chosen = RECORDS if year >= records else EMPTY if year >= data else NO_DATA
        return httpx.Response(chosen.status, headers=chosen.headers, content=chosen.content)


@pytest.fixture
def upstream(respx_mock: respx.MockRouter) -> Upstream:
    """ESR answered from memory by three recordings (conventions §10, kind 3)."""
    return Upstream(respx_mock)


def url(code: int, year: int) -> str:
    return f"{EXPORTS}/{code}/allCountries/marketYear/{year}"


def test_a_run_finds_where_each_group_s_records_begin(
    upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The whole run: 2024 first for each group, then the bisection, each year once, at most 8
    requests a group and 40 in all, a line for each answer and one for each group at the end.
    Soybean cake's 2024 holds no records, so its group ends at that one request."""
    assert probe.main(["--keep", str(tmp_path)]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == (
        "sending at most 40 requests with the key to https://api.fas.usda.gov through "
        "xippios-usda-esr's client, each once: 40 attempts at most"
    )
    assert len(upstream.sent) <= probe.LIMIT
    assert len(set(upstream.sent)) == len(upstream.sent), "no request is sent twice"
    for group in probe.GROUPS:
        mine = [sent for sent in upstream.sent if f"/commodityCode/{group.code}/" in sent]
        assert mine[0] == url(group.code, 2024)
        assert len(mine) <= 1 + probe.STEPS
    assert [sent for sent in upstream.sent if "/901/" in sent] == [url(901, 2024)]
    assert lines[1] == "104 2024: HTTP 200 with 498 records from 2023-08-03"
    assert "104 1962: HTTP 404 with an empty body" in lines
    assert "104 1977: HTTP 200 with []" in lines
    assert lines[-6:] == [
        "104 Wheat - White, from June: the first year with records is 1991 (HTTP 200 with 498 "
        "records from 2023-08-03), the last without 1990 (HTTP 200 with [])",
        "1404 All Upland Cotton, from August: the first year with records is 1901 (HTTP 200 with "
        "498 records from 2023-08-03), the last without 1900 (not sent, the lower end)",
        "401 Corn, from September: the first year with records is 2024 (HTTP 200 with 498 records "
        "from 2023-08-03), the last without 2023 (HTTP 200 with [])",
        "901 Soybean cake & meal, from October: 2024 holds no records (HTTP 200 with []), so no "
        "year is bisected",
        "1601 Cattle Hides - Whole - Excluding Wet Blues, from January: the first year with "
        "records is 1990 (HTTP 200 with 498 records from 2023-08-03), the last without 1989 "
        "(HTTP 404 with an empty body)",
        f"sent {len(upstream.sent)} requests",
    ]


def test_every_request_goes_through_the_package_s_client_with_its_key(
    upstream: Upstream, respx_mock: respx.MockRouter, tmp_path: Path
) -> None:
    """Each request carries this package's User-Agent and the gateway's key header, which the
    client sends to its own base URL."""
    assert probe.main(["--keep", str(tmp_path)]) == 0
    assert {call.request.headers["user-agent"] for call in respx_mock.calls} == {ESR_CLIENT}
    assert all("x-api-key" in call.request.headers for call in respx_mock.calls)
    assert {call.request.url.host for call in respx_mock.calls} == {"api.fas.usda.gov"}


def test_every_answer_is_kept_as_it_came_and_nothing_is_recorded(
    upstream: Upstream, tmp_path: Path
) -> None:
    """A file and a line of the manifest for each request, in the order sent, and no fixture."""
    assert probe.main(["--keep", str(tmp_path)]) == 0
    manifest = (tmp_path / "manifest.tsv").read_text(encoding="utf-8").splitlines()
    assert len(manifest) == len(upstream.sent)
    for line, sent in zip(manifest, upstream.sent, strict=True):
        code, year, path, status, media, size, digest, records, came = line.split("\t")
        content = (tmp_path / f"{code}_{year}.json").read_bytes()
        assert f"{BASE_URL}{path}" == sent == url(int(code), int(year))
        assert (size, digest) == (str(len(content)), hashlib.sha256(content).hexdigest())
        assert (status, records) in {("200", "498"), ("200", "0"), ("404", "0")}
        assert media.split(";")[0] in {"application/json", "text/plain"}
        assert came.endswith("Z")
    assert sorted(path.name for path in tmp_path.iterdir() if path.suffix != ".json") == [
        "manifest.tsv"
    ]


def test_a_run_never_passes_its_limit(
    upstream: Upstream,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The limit is checked before each request, so the run stops before it would pass it, and
    the lines of the groups it ended come first."""
    monkeypatch.setattr(probe, "LIMIT", 10)
    assert probe.main(["--keep", str(tmp_path)]) == 1
    assert len(upstream.sent) == 10
    lines = capsys.readouterr().out.splitlines()
    assert lines[-2].startswith("104 Wheat - White, from June: the first year with records is 1991")
    assert lines[-1] == "stopped after 10 requests: the limit of 10 requests, 10 sent"
    assert len((tmp_path / "manifest.tsv").read_text(encoding="utf-8").splitlines()) == 10


def test_a_run_stops_at_an_answer_it_does_not_read(
    upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A 503 in the bisection ends the run: nothing is sent after it, its answer stays on disk
    with no count of records, and the folder is refused to a second run, which sends nothing
    (conventions §10, kind 4)."""
    upstream.fails = (104, 1962)
    assert probe.main(["--keep", str(tmp_path)]) == 1
    assert upstream.sent == [url(104, 2024), url(104, 1962)]
    assert capsys.readouterr().out.splitlines()[-1] == (
        "stopped after 2 requests: /api/esr/exports/commodityCode/104/allCountries/marketYear/"
        "1962 answered HTTP 503 (text/plain; charset=utf-8)"
    )
    last = (tmp_path / "manifest.tsv").read_text(encoding="utf-8").splitlines()[-1]
    assert last.split("\t")[3::4] == ["503", "-"]
    assert (tmp_path / "104_1962.json").exists()
    with pytest.raises(SystemExit, match="holds a run already; nothing was sent"):
        probe.main(["--keep", str(tmp_path)])
    assert len(upstream.sent) == 2, "a run that stopped is not sent again"
