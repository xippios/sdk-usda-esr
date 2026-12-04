"""The four list tasks answer from the packaged lists and never call upstream.

The packaged files were written from the same answers as those recorded in
``tests/fixtures/<wrapper>/all.json`` (``reference/README.md``), so a task returning exactly
the records parsed from that recording proves the package answers what upstream answered.
Every test here runs with ``respx`` active: a request no route matches fails loudly, and
each test checks that the tasks sent none. Where the recording is mounted, a call would
succeed silently; its route's call count shows that none is made. ``meta`` is core's
``PackagedList.meta`` (sdk-core ADR-0041, decision 1): ``retrieved_at`` the list's fetch
time, ``vintage`` ``None``, and ``request`` without the filters left ``None``.
"""

import ast
import dataclasses
import inspect
import json
import re
from collections import Counter
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
import respx
from pydantic import BaseModel
from xippios.core import InvalidRequestError, PackagedList, UnknownCode
from xippios.core.mcp import cap_result
from xippios.core.testing import ReplayFixture, load_fixture, mcp_call

from xippios.usda.esr import tasks
from xippios.usda.esr.mcp import server
from xippios.usda.esr.models import Commodity, Country, Region, UnitOfMeasure
from xippios.usda.esr.params import PACKAGE

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).parent / "fixtures"
LISTS: list[tuple[str, str, str, str, type[BaseModel], int]] = [
    # task, packaged list, operation it came from, wrapper (fixture directory), model, records
    ("list_commodities", "commodities", "ESRData_GetCommodities", "get_commodities", Commodity, 44),
    ("list_countries", "countries", "ESRData_GetCountries", "get_countries", Country, 211),
    ("list_regions", "regions", "ESRData_GetRegions", "get_regions", Region, 12),
    (
        "list_units_of_measure",
        "unitsOfMeasure",
        "ESRData_GetUnitsOfMeasure",
        "get_units_of_measure",
        UnitOfMeasure,
        5,
    ),
]
IDS = [task for task, *_ in LISTS]
DEFAULT_ROWS, DEFAULT_BYTES = 200, 65_536
"""The family's default MCP result cap (conventions §8)."""
FETCHED = {
    "commodities": datetime(2026, 10, 28, 19, 19, 51, tzinfo=UTC),
    "countries": datetime(2026, 10, 28, 19, 19, 52, tzinfo=UTC),
    "regions": datetime(2026, 10, 28, 19, 19, 53, tzinfo=UTC),
    "unitsOfMeasure": datetime(2026, 10, 28, 19, 19, 53, tzinfo=UTC),
}
"""When the refresh fetched each packaged list, to the second (``reference/README.md``)."""
WHEAT = [101, 102, 103, 104, 105, 106, 107, 201]
"""The commodities whose name holds "wheat": the six classes, All Wheat, Wheat Products."""


def _fetched(name: str) -> datetime:
    """The packaged list's ``fetched``, read from its file by core's ``PackagedList``."""
    return PackagedList.load(PACKAGE, name).fetched


def _recorded(wrapper: str, model: type[BaseModel]) -> list[Any]:
    """The records of ``tests/fixtures/<wrapper>/all.json``, parsed into ``model``."""
    body = json.loads(load_fixture(FIXTURES / wrapper / "all.json").response.body)
    return [model.model_validate(record) for record in body]


def _caps_doc() -> str:
    """The docstring of ``tasks.MCP_CAPS``, the string that follows its assignment, its lines
    joined by single spaces."""
    body = ast.parse(inspect.getsource(tasks)).body
    for node, after in pairwise(body):
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "MCP_CAPS"
            and isinstance(after, ast.Expr)
            and isinstance(after.value, ast.Constant)
        ):
            return " ".join(str(after.value.value).split())
    raise AssertionError("MCP_CAPS has no docstring")


@pytest.mark.anyio
@pytest.mark.respx(assert_all_called=False)
@pytest.mark.parametrize(("task", "name", "endpoint", "wrapper", "model", "count"), LISTS, ids=IDS)
async def test_list_answers_the_recorded_records_without_a_call(
    replay_fixture: ReplayFixture,
    respx_mock: respx.MockRouter,
    task: str,
    name: str,
    endpoint: str,
    wrapper: str,
    model: type[BaseModel],
    count: int,
) -> None:
    """The recording is mounted, so a call would succeed silently; none is made."""
    route = replay_fixture(wrapper, "all")
    result = await getattr(tasks, f"{task}_async")()
    assert route.call_count == 0, f"{task} called upstream"
    assert not respx_mock.calls
    assert result.data == _recorded(wrapper, model), "same records, same values, upstream order"
    assert len(result.data) == count
    assert all(type(record) is model for record in result.data)
    assert result.meta.source == "usda-esr"
    assert result.meta.endpoint == endpoint
    assert result.meta.retrieved_at == _fetched(name) == FETCHED[name], (
        "retrieved_at is when the package fetched the list, its UTC time to the second"
    )
    assert result.meta.vintage is None, "a fetch date is not a release identifier"
    assert result.meta.published_at is None
    assert result.meta.total is None, "upstream reports no count (sdk-core ADR-0034)"
    assert result.meta.request == {}, "a filter left None is left out"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("task", "name", "endpoint"),
    [(task, name, endpoint) for task, name, endpoint, *_ in LISTS],
    ids=IDS,
)
async def test_list_tool_end_to_end(
    respx_mock: respx.MockRouter, task: str, name: str, endpoint: str
) -> None:
    """Every list reaches an agent whole: ``list_countries`` through its own cap."""
    payload = await mcp_call(server, f"usda_esr_{task}", {})
    rows = [record.model_dump(mode="json") for record in getattr(tasks, task)().data]
    assert payload["data"] == rows
    assert "note" not in payload
    assert payload["meta"]["source"] == "usda-esr"
    assert payload["meta"]["endpoint"] == endpoint
    assert datetime.fromisoformat(payload["meta"]["retrieved_at"]) == _fetched(name)
    assert payload["meta"]["vintage"] is None
    assert payload["meta"]["published_at"] is None
    assert payload["meta"]["total"] is None
    assert payload["meta"]["request"] == {}
    assert not respx_mock.calls


def test_no_text_dates_a_packaged_list_by_hand() -> None:
    """When the package fetched a list stands in its file, in each answer's
    ``meta.retrieved_at`` and in the table of ``reference/README.md``, which
    ``tests/test_params.py`` holds to the files, so no list task's docstring, its MCP tool's
    description, nor the docstring of ``tasks`` nor the README states the day by hand, which the
    next refresh would leave false (https://github.com/xippios/sdk-usda-esr/issues/81)."""
    texts = {
        "README.md": (ROOT / "README.md").read_text(encoding="utf-8"),
        "tasks": tasks.__doc__ or "",
        **{task: getattr(tasks, task).__doc__ or "" for task in IDS},
    }
    days = sorted({f"{_fetched(name):%Y-%m-%d}" for _, name, *_ in LISTS})
    assert [(where, day) for where, text in texts.items() for day in days if day in text] == []


def test_the_list_caps() -> None:
    """``list_countries`` has rows of its own and a note naming both filters; ``list_commodities``
    keeps the family's bounds with a note naming ``search``; the filterless lists have no entry
    (conventions §8, sdk-core ADR-0038; https://github.com/xippios/sdk-usda-esr/pull/4)."""
    countries = tasks.MCP_CAPS["list_countries"]
    assert (countries.max_rows, countries.max_bytes) == (250, DEFAULT_BYTES)
    assert countries.note is not None
    assert "region_id" in countries.note
    assert "search" in countries.note
    commodities = tasks.MCP_CAPS["list_commodities"]
    assert (commodities.max_rows, commodities.max_bytes) == (DEFAULT_ROWS, DEFAULT_BYTES)
    assert commodities.note is not None
    assert "search" in commodities.note
    assert "list_regions" not in tasks.MCP_CAPS
    assert "list_units_of_measure" not in tasks.MCP_CAPS


@pytest.mark.anyio
async def test_countries_over_mcp_are_whole_under_their_own_cap(
    respx_mock: respx.MockRouter,
) -> None:
    """211 countries, past the default cap of 200 rows: ``list_countries``'s own cap of
    250 lets every one through, 9990 UNKNOWN last, and every region and a search come
    back whole as well."""
    every = await mcp_call(server, "usda_esr_list_countries", {})
    countries = tasks.list_countries().data
    assert every["data"] == [country.model_dump(mode="json") for country in countries]
    assert len(every["data"]) == 211
    assert len(every["data"]) > DEFAULT_ROWS, "past the default cap"
    assert "note" not in every, "whole: nothing is cut, so no note"
    assert every["data"][-1]["country_code"] == 9990
    text = cap_result(tasks.list_countries(), tasks.MCP_CAPS["list_countries"])
    assert len(text.encode()) < DEFAULT_BYTES, "within the default byte bound it keeps"
    regions = Counter(country.region_id for country in countries)
    for region_id, count in regions.items():
        payload = await mcp_call(server, "usda_esr_list_countries", {"region_id": region_id})
        assert len(payload["data"]) == count, region_id
        assert "note" not in payload, region_id
        assert payload["meta"]["request"] == {"region_id": region_id}
    united = await mcp_call(server, "usda_esr_list_countries", {"search": "united"})
    assert [row["country_code"] for row in united["data"]] == [4120, 5200, 7830]
    assert united["meta"]["request"] == {"search": "united"}
    assert not respx_mock.calls


def test_the_caps_docstring_states_the_countries_answer_as_measured() -> None:
    """The docstring of ``MCP_CAPS`` states the bytes of the whole countries answer over MCP, its
    records and its ``meta`` with the regions' names, measured here on the packaged list, so a
    change of the list or of the envelope fails here until the figure follows
    (https://github.com/xippios/sdk-usda-esr/issues/91)."""
    text = cap_result(tasks.list_countries(), tasks.MCP_CAPS["list_countries"])
    size = len(text.encode())
    assert size < DEFAULT_BYTES, "within the default byte bound it keeps"
    assert "names" in json.loads(text)["meta"], "the regions' names are counted"
    stated = re.search(r"([\d,]+) bytes of compact JSON over MCP", _caps_doc())
    assert stated is not None, "the docstring states the size"
    assert int(stated.group(1).replace(",", "")) == size


def test_the_country_note_is_what_an_agent_reads_when_the_list_outgrows_its_cap() -> None:
    """Not reachable with the packaged 211 countries; with the row bound lowered to the
    default the same cap shows the text an agent would read past 250 rows."""
    cap = dataclasses.replace(tasks.MCP_CAPS["list_countries"], max_rows=DEFAULT_ROWS)
    payload = json.loads(cap_result(tasks.list_countries(), cap))
    assert len(payload["data"]) == DEFAULT_ROWS
    assert payload["note"] == (
        "showing 200 of 211 rows (cap: 200 rows or 65536 bytes); pass region_id, e.g. 11 "
        '(WESTERN HEMISPHERE), or search, e.g. "korea" or "1220", to narrow by region or by '
        "code, name, description or GENC code"
    )


@pytest.mark.anyio
async def test_commodities_over_mcp_are_whole_and_search_narrows(
    respx_mock: respx.MockRouter,
) -> None:
    every = await mcp_call(server, "usda_esr_list_commodities", {})
    assert len(every["data"]) == 44
    assert "note" not in every
    assert every["data"][3] == {
        "commodity_code": 104,
        "commodity_name": "Wheat - White",
        "unit_id": 1,
    }
    wheat = await mcp_call(server, "usda_esr_list_commodities", {"search": "wheat"})
    assert [row["commodity_code"] for row in wheat["data"]] == WHEAT
    assert wheat["meta"]["request"] == {"search": "wheat"}
    assert not respx_mock.calls


def test_list_countries_by_region(respx_mock: respx.MockRouter) -> None:
    every = tasks.list_countries().data
    western = tasks.list_countries(region_id=11)
    assert len(western.data) == 40
    assert western.data[:3] == [c for c in every if c.region_id == 11][:3]
    assert [c.country_code for c in western.data[:3]] == [1010, 1220, 1610], "upstream order"
    assert western.data == [c for c in every if c.region_id == 11]
    assert western.meta.request == {"region_id": 11}
    assert western.meta.names == {"region_id": {"11": "WESTERN HEMISPHERE"}}, (
        "a country's region named by the packaged regions (#85)"
    )
    assert len(tasks.list_countries().meta.names["region_id"]) == 12, "every region has a country"
    none = tasks.list_countries(region_id=11, search="atlantis")
    assert none.data == []
    assert none.meta.names == {"region_id": {"11": "WESTERN HEMISPHERE"}}, (
        "the region asked for, though no row names it (conventions §4)"
    )
    eastern = tasks.list_countries(region_id=3).data
    assert [c.country_code for c in eastern] == [4290, 4350]  # GDR, Czechoslovakia
    european_union = [c.country_code for c in tasks.list_countries(region_id=1).data]
    assert len(european_union) == 27
    assert european_union[0] == 1, "the aggregate itself, as upstream sends it"
    assert {4120, 4230} <= set(european_union), "UK; Belgium-Luxembourg as one code"
    croatia = tasks.list_countries(search="4791").data
    assert [c.region_id for c in croatia] == [2], "Croatia in OTHER EUROPE, as ESR sends it"
    region_ids = {r.region_id for r in tasks.list_regions().data}
    by_region = {rid: tasks.list_countries(region_id=rid).data for rid in region_ids}
    assert all(by_region.values()), "every region holds a country"
    assert sum(len(countries) for countries in by_region.values()) == 211
    assert not respx_mock.calls


def test_an_unknown_region_is_refused_naming_the_closest(respx_mock: respx.MockRouter) -> None:
    """A region the packaged ``regions`` list lacks is refused by core's check, naming the
    closest ids, where it answered an empty list (https://github.com/xippios/sdk-usda-esr/issues/27;
    sdk-core ADR-0045): every region of the list holds a country, so an empty list could only
    mean a mistyped id."""
    with pytest.raises(UnknownCode) as info:
        tasks.list_countries(region_id=12)
    error = info.value
    assert (error.param, error.value, error.list_name) == ("region_id", 12, "regions")
    assert error.fetched == _fetched("regions")
    assert error.closest[0] == (11, "WESTERN HEMISPHERE")
    assert error.source == "usda-esr"
    assert "Nothing was sent." in str(error)
    with pytest.raises(UnknownCode, match="0 is not a region_id in the packaged regions list"):
        tasks.list_countries(region_id=0)
    with pytest.raises(InvalidRequestError, match="is not an integer code: region_id takes"):
        tasks.list_countries(region_id="11")  # type: ignore[arg-type]
    assert not respx_mock.calls


def test_list_countries_search_by_code_or_name_ignoring_case(
    respx_mock: respx.MockRouter,
) -> None:
    united = tasks.list_countries(search="united")
    assert [(c.country_code, c.country_description.strip()) for c in united.data] == [
        (4120, "UNITED KINGDOM"),
        (5200, "UNITED ARAB EMIRATES"),
        (7830, "TANZANIA, UNITED REPUBLIC OF"),
    ]
    assert united.meta.request == {"search": "united"}
    assert tasks.list_countries(search="UNITED").data == united.data
    assert tasks.list_countries(search="United").data == united.data
    assert [c.country_code for c in tasks.list_countries(search="korea").data] == [5790, 5800]
    assert [c.country_code for c in tasks.list_countries(search="1220").data] == [1220]
    assert [c.country_code for c in tasks.list_countries(search="122").data] == [1220], "digits"
    assert [c.country_code for c in tasks.list_countries(search="u king").data] == [4120], (
        "the short name"
    )
    both = tasks.list_countries(region_id=11, search="can")
    assert [c.country_code for c in both.data] == [1220, 2270, 2470]
    assert both.meta.request == {"region_id": 11, "search": "can"}
    assert tasks.list_countries(search="atlantis").data == []
    assert not respx_mock.calls


def test_list_countries_search_matches_the_genc_code(respx_mock: respx.MockRouter) -> None:
    """``"deu"`` occurs in no ESR code or name, only in Germany's GENC code; fields are
    matched one at a time, so ``"eu"`` finds the European Union by name and Germany by
    ``DEU``."""
    germany = tasks.list_countries(search="deu")
    assert [(c.country_code, c.genc_code) for c in germany.data] == [(4280, "DEU")]
    assert tasks.list_countries(search="DEU").data == germany.data
    assert [c.country_code for c in tasks.list_countries(search="eu").data] == [1, 4280]
    assert not respx_mock.calls


def test_list_countries_search_skips_a_null_genc_code(respx_mock: respx.MockRouter) -> None:
    """Upstream sends ``gencCode: null`` for 50 countries; a search passes over the null
    without raising and still finds them by code or name."""
    every = tasks.list_countries().data
    assert sum(c.genc_code is None for c in every) == 50
    european_union = tasks.list_countries(search="european union").data
    assert [(c.country_code, c.genc_code) for c in european_union] == [(1, None)]
    assert tasks.list_countries(search="none").data == [], "a null is not the text 'None'"
    assert len(tasks.list_countries(search="").data) == 211, "an empty search keeps every one"
    assert not respx_mock.calls


def test_countries_keep_upstream_padding(respx_mock: respx.MockRouter) -> None:
    canada = tasks.list_countries(search="1220").data
    assert canada == [
        Country(
            country_code=1220,
            country_name="CANADA  ",
            country_description="CANADA" + " " * 25,
            region_id=11,
            genc_code="CAN",
        )
    ]
    every = tasks.list_countries().data
    assert {c.country_code for c in every if len(c.country_name) != 8} == {9990}
    assert {c.country_code for c in every if len(c.country_description) != 31} == {1, 9990}
    assert not respx_mock.calls


def test_list_commodities_search(respx_mock: respx.MockRouter) -> None:
    wheat = tasks.list_commodities(search="wheat")
    assert [c.commodity_code for c in wheat.data] == WHEAT
    assert wheat.meta.request == {"search": "wheat"}
    assert tasks.list_commodities(search="WHEAT").data == wheat.data
    assert tasks.list_commodities(search="104").data == [
        Commodity(commodity_code=104, commodity_name="Wheat - White", unit_id=1)
    ]
    assert [c.commodity_code for c in tasks.list_commodities(search="14").data] == [
        1401,
        1402,
        1403,
        1404,
        1498,  # Rice - LG Rough: the code matches as text
        1499,
    ]
    cotton = [c.commodity_code for c in tasks.list_commodities(search="cotton").data]
    assert cotton == [1201, 1202, 1203, 1301, 1401, 1402, 1403, 1404]
    assert tasks.list_commodities(search="unobtainium").data == []
    assert not respx_mock.calls


def test_regions_and_units_as_upstream_sends_them(respx_mock: respx.MockRouter) -> None:
    regions = tasks.list_regions().data
    assert [(r.region_id, r.region_name) for r in regions][:2] == [(10, "AFRICA"), (7, "CHINA")]
    assert regions[-1] == Region(region_id=11, region_name="WESTERN HEMISPHERE")
    units = tasks.list_units_of_measure().data
    assert [(u.unit_id, u.unit_names) for u in units] == [
        (1, "Metric Tons"),
        (2, "Running Bales"),
        (3, "Pieces"),
        (4, "NUMBER"),
        (5, "Pounds"),
    ]
    assert not respx_mock.calls


def test_list_routes_are_whole_over_http(respx_mock: respx.MockRouter) -> None:
    """The cap is the MCP server's; HTTP answers every record."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from xippios.usda.esr.http import router

    app = FastAPI()
    app.include_router(router)
    http = TestClient(app)
    countries = http.get("/usda-esr/list_countries")
    assert countries.status_code == 200, countries.text
    assert len(countries.json()["data"]) == 211
    western = http.get("/usda-esr/list_countries", params={"region_id": 11}).json()
    assert len(western["data"]) == 40
    assert western["meta"]["request"] == {"region_id": 11}
    assert western["meta"]["vintage"] is None
    regions = http.get("/usda-esr/list_regions").json()
    assert len(regions["data"]) == 12
    assert regions["meta"]["request"] == {}
    assert not respx_mock.calls
