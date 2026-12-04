"""Replay tests for the endpoint wrappers (layer 1), against the answers recorded 2026-10-25.

What was sent is compared through ``sent_urls(route)``, never a request kept from
``route.calls``.
"""

import json
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
import respx
from xippios.core import UpstreamModel, ValidationError, parse
from xippios.core.testing import ReplayFixture, fixture_path, load_fixture, sent_urls

from xippios.usda.esr import api
from xippios.usda.esr._client import BASE_URL, client
from xippios.usda.esr.enums import UnitId
from xippios.usda.esr.models import (
    Commodity,
    CommodityData,
    Country,
    DataReleaseInfo,
    Region,
    UnitOfMeasure,
)

pytestmark = pytest.mark.anyio

FIXTURES = Path(__file__).parent / "fixtures"


async def test_get_commodities(replay_fixture: Callable[[str, str], respx.Route]) -> None:
    route = replay_fixture("get_commodities", "all")
    commodities = (await api.get_commodities()).payload
    assert len(commodities) == 44
    assert commodities[0] == Commodity(commodity_code=101, commodity_name="Wheat - HRW", unit_id=1)
    by_code = {c.commodity_code: c for c in commodities}
    assert by_code[104].commodity_name == "Wheat - White"
    assert by_code[401].commodity_name == "Corn"
    assert by_code[801].commodity_name == "Soybeans"
    assert by_code[1404] == Commodity(
        commodity_code=1404, commodity_name="All Upland Cotton", unit_id=UnitId.RUNNING_BALES
    )
    assert (min(by_code), max(by_code)) == (101, 1702)
    assert {c.unit_id for c in commodities} <= {member.value for member in UnitId}
    assert sent_urls(route) == [f"{BASE_URL}/api/esr/commodities"]


async def test_get_countries(replay_fixture: Callable[[str, str], respx.Route]) -> None:
    route = replay_fixture("get_countries", "all")
    countries = (await api.get_countries()).payload
    assert len(countries) == 211
    by_code = {c.country_code: c for c in countries}
    assert by_code[1220] == Country(
        country_code=1220,
        country_name="CANADA  ",
        country_description="CANADA" + " " * 25,
        region_id=11,
        genc_code="CAN",
    ), "names verbatim, upstream's padding kept"
    assert by_code[1].country_description == "EUROPEAN UNION - 27"
    assert by_code[1].genc_code is None
    assert by_code[9990].region_id == 99
    assert sum(c.genc_code is None for c in countries) == 50
    assert (min(by_code), max(by_code)) == (1, 9990)
    assert sent_urls(route) == [f"{BASE_URL}/api/esr/countries"]


async def test_get_regions(replay_fixture: Callable[[str, str], respx.Route]) -> None:
    route = replay_fixture("get_regions", "all")
    regions = (await api.get_regions()).payload
    assert len(regions) == 12
    assert regions[0] == Region(region_id=10, region_name="AFRICA")
    assert {r.region_id: r.region_name for r in regions}[99] == "UNKNOWN"
    assert sorted(r.region_id for r in regions) == [*range(1, 12), 99]
    assert sent_urls(route) == [f"{BASE_URL}/api/esr/regions"]


async def test_every_country_names_a_listed_region(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    replay_fixture("get_countries", "all")
    replay_fixture("get_regions", "all")
    regions = {r.region_id for r in (await api.get_regions()).payload}
    assert {c.region_id for c in (await api.get_countries()).payload} == regions


async def test_get_units_of_measure(replay_fixture: Callable[[str, str], respx.Route]) -> None:
    route = replay_fixture("get_units_of_measure", "all")
    units = (await api.get_units_of_measure()).payload
    assert units == [
        UnitOfMeasure(unit_id=1, unit_names="Metric Tons"),
        UnitOfMeasure(unit_id=2, unit_names="Running Bales"),
        UnitOfMeasure(unit_id=3, unit_names="Pieces"),
        UnitOfMeasure(unit_id=4, unit_names="NUMBER"),
        UnitOfMeasure(unit_id=5, unit_names="Pounds"),
    ]
    assert sent_urls(route) == [f"{BASE_URL}/api/esr/unitsOfMeasure"]


async def test_get_data_release_info(replay_fixture: Callable[[str, str], respx.Route]) -> None:
    route = replay_fixture("get_data_release_info", "all")
    answer = await api.get_data_release_info()
    releases = answer.payload.records
    assert len(releases) == 44
    assert answer.payload.printed == ["2026-10-22T08:30:42.67"] * 44, (
        "each releaseTimeStamp as upstream sent it, in the records' order, beside no record"
    )
    wheat = next(r for r in releases if r.commodity_code == 104)
    # The record equals one built from its values: no text of the time stands beside it
    # (https://github.com/xippios/sdk-usda-esr/issues/69).
    assert wheat == DataReleaseInfo(
        commodity_code=104,
        market_year_start=date(2026, 6, 1),
        market_year_end=date(2027, 5, 31),
        market_year=2027,
        release_time_stamp=datetime(2026, 10, 22, 8, 30, 42, 670000),
    )
    assert type(wheat) is DataReleaseInfo
    assert wheat.release_time_stamp.tzinfo is None, "no zone invented"
    assert {r.release_time_stamp for r in releases} == {datetime(2026, 10, 22, 8, 30, 42, 670000)}
    by_code = {r.commodity_code: r for r in releases}
    # the market year is named by its end year and differs per commodity
    assert (by_code[401].market_year_start, by_code[401].market_year_end) == (
        date(2026, 9, 1),
        date(2027, 8, 31),
    )
    assert by_code[1404].market_year_start == date(2026, 8, 1)
    assert (by_code[1701].market_year, by_code[1701].market_year_start) == (2026, date(2026, 1, 1))
    assert all(r.market_year == r.market_year_end.year for r in releases)
    assert sent_urls(route) == [f"{BASE_URL}/api/esr/datareleasedates"]


async def test_the_release_list_names_every_commodity(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    replay_fixture("get_data_release_info", "all")
    replay_fixture("get_commodities", "all")
    released = {r.commodity_code for r in (await api.get_data_release_info()).payload.records}
    assert released == {c.commodity_code for c in (await api.get_commodities()).payload}


async def test_get_country_data(replay_fixture: Callable[[str, str], respx.Route]) -> None:
    route = replay_fixture("get_country_data", "wheat_white_canada_2024")
    records = (await api.get_country_data(104, 1220, 2024)).payload
    assert len(records) == 54
    assert records[0] == CommodityData(
        commodity_code=104,
        country_code=1220,
        weekly_exports=Decimal(0),
        accumulated_exports=Decimal(0),
        outstanding_sales=Decimal(311),
        gross_new_sales=Decimal(311),
        current_my_net_sales=Decimal(311),
        current_my_total_commitment=Decimal(311),
        next_my_outstanding_sales=Decimal(0),
        next_my_net_sales=Decimal(0),
        unit_id=UnitId.METRIC_TONS,
        week_ending_date=date(2023, 6, 1),
    )
    assert records[-1].week_ending_date == date(2024, 6, 6)
    assert records[-1].accumulated_exports == Decimal(16217)
    assert [r.week_ending_date for r in records] == sorted(r.week_ending_date for r in records)
    assert sent_urls(route) == [
        f"{BASE_URL}/api/esr/exports/commodityCode/104/countryCode/1220/marketYear/2024"
    ]


async def test_get_all_countries_data(replay_fixture: Callable[[str, str], respx.Route]) -> None:
    """``allCountries``: one record per destination and week, no paging. Cottonseed 2024:
    498 records for 11 destinations, 139,119 bytes of JSON."""
    route = replay_fixture("get_all_countries_data", "cottonseed_2024")
    records = (await api.get_all_countries_data(1201, 2024)).payload
    assert len(records) == 498
    destinations = {r.country_code for r in records}
    assert len(destinations) == 11
    assert {1220, 2010, 5880} <= destinations
    assert {r.commodity_code for r in records} == {1201}
    assert {r.unit_id for r in records} == {UnitId.METRIC_TONS}
    assert min(r.current_my_net_sales for r in records) == Decimal(-1615), "net sales can be < 0"
    # cottonseed's market year 2024 runs August 2023 to July 2024
    weeks = {r.week_ending_date for r in records}
    assert (min(weeks), max(weeks), len(weeks)) == (date(2023, 8, 3), date(2024, 8, 1), 53)
    assert sent_urls(route) == [
        f"{BASE_URL}/api/esr/exports/commodityCode/1201/allCountries/marketYear/2024"
    ]


async def test_valid_codes_without_exports_are_an_empty_list(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    route = replay_fixture("get_all_countries_data", "rye_2024")
    assert (await api.get_all_countries_data(501, 2024)).payload == []
    assert route.call_count == 1


async def test_quantities_are_whole_numbers_as_recorded(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    replay_fixture("get_all_countries_data", "cottonseed_2024")
    records = (await api.get_all_countries_data(1201, 2024)).payload
    quantities = [
        value
        for record in records
        for value in record.model_dump().values()
        if isinstance(value, Decimal)
    ]
    assert len(quantities) == 8 * 498
    assert all(value == value.to_integral_value() for value in quantities)


def test_the_release_time_is_one_parsed_field_without_a_text_beside_it() -> None:
    """``releaseTimeStamp`` reads into the naive ``datetime`` that keeps every digit upstream
    sends, ``"2026-10-22T08:30:42.67"`` as 670,000 microseconds, and the record keeps no text
    of it: no private attribute, no validator of its own, no property; a dump, a copy and a
    revalidation are the five fields alone (https://github.com/xippios/sdk-usda-esr/issues/60,
    part 3; https://github.com/xippios/sdk-usda-esr/issues/69).
    The record is an input of the test, not an answer from ESR.
    """
    fixture = load_fixture(fixture_path(FIXTURES, "get_data_release_info", "all"))
    body = json.loads(fixture.response.body)
    releases = parse(
        list[DataReleaseInfo], body, source="usda-esr", endpoint="ESRData_GetDataReleaseInfo"
    )
    assert {record["releaseTimeStamp"] for record in body} == {"2026-10-22T08:30:42.67"}
    assert {r.release_time_stamp for r in releases} == {datetime(2026, 10, 22, 8, 30, 42, 670000)}
    assert all(r.release_time_stamp.tzinfo is None for r in releases), "upstream states no zone"
    assert DataReleaseInfo.__private_attributes__ == {}, "no text kept beside the time"
    assert not hasattr(releases[0], "release_time_stamp_text")
    record = releases[0]
    for dumped in (record.model_dump(), record.model_dump(mode="json")):
        assert set(dumped) == set(DataReleaseInfo.model_fields), "the five fields only"
    assert record.model_dump(mode="json")["release_time_stamp"] == "2026-10-22T08:30:42.670000"
    for dumped in (record.model_dump(), record.dump_upstream()):
        assert DataReleaseInfo.model_validate(dumped) == record, "the time alone round-trips"


def test_records_serialise_snake_case_with_numbers_and_iso_dates() -> None:
    record = parse(
        CommodityData,
        {
            "commodityCode": 104,
            "countryCode": 1220,
            "weeklyExports": 0,
            "accumulatedExports": 16217,
            "outstandingSales": 0,
            "grossNewSales": 0,
            "currentMYNetSales": -5,
            "currentMYTotalCommitment": 16217,
            "nextMYOutstandingSales": 883,
            "nextMYNetSales": 0,
            "unitId": 1,
            "weekEndingDate": "2024-06-06T00:00:00",
        },
        source="usda-esr",
        endpoint="ESRData_GetCountryData",
    )
    dumped = record.model_dump(mode="json")
    assert dumped["week_ending_date"] == "2024-06-06"
    assert dumped["accumulated_exports"] == 16217
    assert isinstance(dumped["accumulated_exports"], int), (
        "a JSON number, an integer where the Decimal has no fractional digits (sdk-core#478)"
    )
    assert dumped["current_my_net_sales"] == -5
    assert set(dumped) == set(CommodityData.model_fields)


def test_a_week_ending_date_with_a_time_fails_the_answer() -> None:
    """pydantic takes a midnight for a ``date`` and refuses any other time, so a time ESR
    might start sending would fail loudly instead of being dropped."""
    with pytest.raises(ValidationError, match="weekEndingDate"):
        parse(
            CommodityData,
            {
                "commodityCode": 104,
                "countryCode": 1220,
                "weeklyExports": 0,
                "accumulatedExports": 0,
                "outstandingSales": 0,
                "grossNewSales": 0,
                "currentMYNetSales": 0,
                "currentMYTotalCommitment": 0,
                "nextMYOutstandingSales": 0,
                "nextMYNetSales": 0,
                "unitId": 1,
                "weekEndingDate": "2024-06-06T08:30:00",
            },
            source="usda-esr",
            endpoint="ESRData_GetCountryData",
        )


FIELDS: dict[str, tuple[str, str, type[UpstreamModel]]] = {
    "ESRData_GetCommodities": ("get_commodities", "all", Commodity),
    "ESRData_GetCountries": ("get_countries", "all", Country),
    "ESRData_GetRegions": ("get_regions", "all", Region),
    "ESRData_GetUnitsOfMeasure": ("get_units_of_measure", "all", UnitOfMeasure),
    "ESRData_GetDataReleaseInfo": ("get_data_release_info", "all", DataReleaseInfo),
    "ESRData_GetCountryData": ("get_country_data", "wheat_white_canada_2024", CommodityData),
    "ESRData_GetAllCountriesData": ("get_all_countries_data", "cottonseed_2024", CommodityData),
}
"""Each of the seven operations, one recording of it, its wrapper and case, and the model that
reads its records: the answers whose field names the live run compares
(https://github.com/xippios/sdk-usda-esr/issues/71)."""

ADDED = "exportsInTransit"
"""The name of the field that a replay adds, which no model reads."""


def _path(wrapper: str, case: str) -> str:
    """The path that the recording ``wrapper``/``case`` answered, as ``client`` sends it."""
    return httpx.URL(load_fixture(fixture_path(FIXTURES, wrapper, case)).request.url).path


@pytest.mark.parametrize("operation", FIELDS)
async def test_the_models_read_every_field_esr_was_recorded_sending(
    operation: str,
    replay_fixture: ReplayFixture,
    assert_fields_read: Callable[[type[UpstreamModel], object, str], None],
) -> None:
    """Each operation's recorded answer, read as the live run reads it, ``client.get_answer`` on
    its path: the model reads every field of every record."""
    wrapper, case, model = FIELDS[operation]
    replay_fixture(wrapper, case)
    answer = await client.get_answer(_path(wrapper, case))
    assert_fields_read(model, answer.payload, operation)


@pytest.mark.parametrize("operation", FIELDS)
async def test_a_field_esr_adds_fails_the_check_naming_it(
    operation: str,
    respx_mock: respx.MockRouter,
    assert_fields_read: Callable[[type[UpstreamModel], object, str], None],
) -> None:
    """NOT RECORDED: each operation's recorded answer with one field added to its first record,
    ``exportsInTransit``, a form that ESR was not seen to send (conventions §10, kind 4). The
    model would ignore it and the answer parses, so the check fails, naming the field and the
    model and never the value, since the log of the live run is public
    (https://github.com/xippios/sdk-usda-esr/issues/71; conventions §10)."""
    wrapper, case, model = FIELDS[operation]
    recorded = load_fixture(fixture_path(FIXTURES, wrapper, case))
    records = json.loads(recorded.response.body)
    records[0] = {**records[0], ADDED: 271828}
    respx_mock.get(recorded.request.url).mock(return_value=httpx.Response(200, json=records))
    answer = await client.get_answer(_path(wrapper, case))
    assert model.model_validate(answer.payload[0]), "the model reads the record, the field ignored"
    with pytest.raises(pytest.fail.Exception) as failed:
        assert_fields_read(model, answer.payload, operation)
    assert str(failed.value) == (
        f"{operation}: ESR sends exportsInTransit, which {model.__name__} does not read; add "
        "each to the model"
    )
    assert "271828" not in str(failed.value), "a value is never named"


UNIT_RECORDINGS = [
    ("get_country_data", "wheat_white_canada_2027"),
    ("get_all_countries_data", "all_upland_cotton_2026"),
    ("get_all_countries_data", "hides_1601_2025"),
    ("get_all_countries_data", "hides_1606_2025"),
    ("get_all_countries_data", "hides_1605_2025"),
    ("get_all_countries_data", "beef_muscle_cuts_2025"),
]
"""The exports recordings of 2026-12-04 that hold records, in metric tons, running bales,
pieces, NUMBER, pounds and metric tons (https://github.com/xippios/sdk-usda-esr/issues/25)."""


@pytest.mark.parametrize(("wrapper", "case"), UNIT_RECORDINGS)
async def test_every_unit_recorded_sends_the_fields_the_model_reads(
    wrapper: str,
    case: str,
    replay_fixture: ReplayFixture,
    assert_fields_read: Callable[[type[UpstreamModel], object, str], None],
) -> None:
    """An exports record in another unit sends no field that the wheat and cottonseed records
    lack: the model reads every field of every record kept."""
    replay_fixture(wrapper, case)
    answer = await client.get_answer(_path(wrapper, case))
    assert_fields_read(CommodityData, answer.payload, case)


async def test_an_answer_without_records_fails_the_check(
    replay_fixture: ReplayFixture,
    assert_fields_read: Callable[[type[UpstreamModel], object, str], None],
) -> None:
    """Rye 2024 for every country, ESR's recorded ``[]``: no record holds a name to compare, so
    the check fails rather than pass an answer it could not read."""
    replay_fixture("get_all_countries_data", "rye_2024")
    answer = await client.get_answer(_path("get_all_countries_data", "rye_2024"))
    with pytest.raises(pytest.fail.Exception) as failed:
        assert_fields_read(CommodityData, answer.payload, "ESRData_GetAllCountriesData")
    assert str(failed.value) == "ESRData_GetAllCountriesData: the answer holds no record to compare"
