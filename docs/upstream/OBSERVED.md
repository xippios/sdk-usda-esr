# What ESR does but never documents

Notes, written by hand, on what USDA FAS Export Sales Reporting's API does that no page of
this snapshot states (sdk-core's conventions §3, sdk-core ADR-0028), and, under "What FAS
states of its data", on what no page read states of ESR's data: which quantity each field
holds, whether the data is released with FAS's weekly summary, and the zone of its release
time. Those three notes quote what the pages read do state, 7 CFR part 20, which this
snapshot keeps, and FAS's program page, which it does not, as the evidence of what they leave
unstated. The two Swagger documents under `openapi/` are the reference for names and
parameters: they type the path parameters `commodityCode`, `countryCode` and `marketYear` as
`int32` and describe every operation's answer as HTTP 200 with a schema of `type: object`,
and they define no schema beside it. The answers' shapes, ESR's empty answers and its
refusals below come from the wire, and `models.py`, `_client.classify` and `tests/fixtures/`
follow it. `scripts/refresh_upstream.py` neither writes nor checks this file, and
`FETCHED.md` lists it in a row of its own.

A note on the API ends with its probe, a paragraph that opens `Probe:`: the date, the
operation, by the `operationId` the snapshot gives it, and the sample. A sample recorded as a
fixture is named by its path under `tests/fixtures/`, whose `recorded_at` gives the time of
the request. A probe that kept no answer says so and names its request, with its date where
the text that held the note gave one. A note on what FAS states of its data ends instead with
the pages read, in place of an operation, in a paragraph that opens `Observed:`: the date, a
page of the snapshot by its file under `docs/upstream/pages/` and the sections read, any
other page by its URL with how it was read, and the probes and recordings of the API that the
note rests on beside them. The notes moved here on 2026-11-20 from `CLAUDE.md` and the
docstring of `params.EARLIEST_MARKET_YEAR`; no request was sent to write them. The notes on
where ESR's data begins come from one run of `scripts/probe_first_years.py` on 2026-12-04,
which kept its answers outside the repository. The notes on what FAS states of its data quote
FAS's program page as the maintainer saved it in a browser on 2026-12-04, since it answers
403 to the snapshot script: the repository keeps no copy, and the notes name it by its URL,
that date and its sha256 (the maintainer's decision of 2026-12-04).

## The answers' shapes

### Codes are integers on the wire

The answers carry every code as a JSON integer, as the snapshot types the path parameters:
`commodityCode`, `countryCode`, `regionId` and `unitId` in the lists, `commodityCode`,
`countryCode` and `unitId` in the exports records, and `commodityCode` and `marketYear` in
the release list.

Probe: 2026-10-25, `ESRData_GetCommodities`, `ESRData_GetCountries`,
`ESRData_GetCountryData` and `ESRData_GetDataReleaseInfo`; samples
`tests/fixtures/get_commodities/all.json`, `tests/fixtures/get_countries/all.json`,
`tests/fixtures/get_country_data/wheat_white_canada_2024.json` and
`tests/fixtures/get_data_release_info/all.json`.

### The four lists

The commodities are 44, codes 101 to 1702, each with `commodityCode`, `commodityName` and
`unitId`. The countries are 211, codes 1 to 9990, each with `countryCode`, `countryName`,
`countryDescription`, `regionId` and `gencCode`, the two names padded with spaces, nearly
every `countryName` to 8 characters (`"CANADA  "`) and nearly every `countryDescription`
to 31. The regions are 12, each with `regionId` and `regionName`, and 99 is `UNKNOWN`. The
units are 5, each with `unitId` and `unitNames`, the field's name plural.

Probe: 2026-10-25, `ESRData_GetCommodities`, `ESRData_GetCountries`, `ESRData_GetRegions`
and `ESRData_GetUnitsOfMeasure`; samples `tests/fixtures/get_commodities/all.json`,
`tests/fixtures/get_countries/all.json`, `tests/fixtures/get_regions/all.json` and
`tests/fixtures/get_units_of_measure/all.json`.

### The exports records

An exports answer holds one record per destination and week, each with `commodityCode`,
`countryCode`, eight quantities as JSON integers (`weeklyExports`, `accumulatedExports`,
`outstandingSales`, `grossNewSales`, `currentMYNetSales`, `currentMYTotalCommitment`,
`nextMYOutstandingSales` and `nextMYNetSales`), `unitId` and `weekEndingDate`, a midnight
without a zone (`2023-06-01T00:00:00`). `currentMYNetSales` can be negative. Wheat white
(104) to Canada (1220) is 54 weeks in market year 2024, from 2023-06-01 to 2024-06-06, and
53 weeks in 2023, from 2022-06-02 to 2023-06-01. In its current market year, 2027, it was 26
weeks on 2026-12-04, from 2026-06-04 to 2026-11-26.

Probe: 2026-10-25, 2026-10-28 and 2026-12-04, `ESRData_GetCountryData`; samples
`tests/fixtures/get_country_data/wheat_white_canada_2024.json`, recorded 2026-10-25,
`tests/fixtures/get_country_data/wheat_white_canada_2023.json`, recorded 2026-10-28, and
`tests/fixtures/get_country_data/wheat_white_canada_2027.json`, recorded 2026-12-04.

### The quantities in each unit

A record's `unitId` is its commodity's unit in the commodities list, and its eight
quantities are whole numbers in each of the five units, none null: All Upland Cotton (1404)
in running bales (2), 1,587 records to every country in market year 2026; whole cattle hides
(1601) in pieces (3), 1,007 records in 2025; unsplit cattle wet blues (1606) in NUMBER (4),
829 records in 2025; other cattle hides and skins (1605) in pounds (5), 71 records in 2025;
and fresh, chilled or frozen muscle cuts of beef (1701) in metric tons (1), 3,600 records in
2025. The calendar-year market year 2025 of the last four runs to the week ending
2026-01-01. Of the three commodities in NUMBER, 1604, 1606 and 1607, cattle hides cut into
croupons (1604) answered `[]` for market year 2025, and 1607 was not asked. The recordings of
1404, 1601, 1606 and 1701 keep the newest weeks of their answers, each with the answer's
count of records.

Probe: 2026-12-04, `ESRData_GetAllCountriesData`; samples
`tests/fixtures/get_all_countries_data/all_upland_cotton_2026.json`,
`tests/fixtures/get_all_countries_data/hides_1601_2025.json`,
`tests/fixtures/get_all_countries_data/hides_1606_2025.json`,
`tests/fixtures/get_all_countries_data/hides_1605_2025.json`,
`tests/fixtures/get_all_countries_data/beef_muscle_cuts_2025.json` and
`tests/fixtures/get_all_countries_data/hides_1604_2025.json`, each recorded 2026-12-04.

### A week that straddles two market years comes in each

The week ending 2023-06-01 is in both answers of wheat white to Canada, market year 2023
and market year 2024, with other values: 2023's record has `weeklyExports` 285 and
`accumulatedExports` 11060, 2024's 0 and 0, its accumulation starting again. A week that
straddles two market years comes in each, and a record carries no market year.

Probe: 2026-10-25 and 2026-10-28, `ESRData_GetCountryData`; samples
`tests/fixtures/get_country_data/wheat_white_canada_2024.json`, recorded 2026-10-25, and
`tests/fixtures/get_country_data/wheat_white_canada_2023.json`, recorded 2026-10-28.

### `allCountries` has no paging

The every-country form answers all of a market year's records in one body, without paging:
cottonseed (1201) in market year 2024 is 498 records for 11 destinations, a body of 139,119
bytes, and wheat HRW (101) in 2024 was 1,136 records for 28 destinations, 319,532 bytes.

Probe: 2026-10-25, `ESRData_GetAllCountriesData`; sample
`tests/fixtures/get_all_countries_data/cottonseed_2024.json`. The request for wheat HRW,
`GET /api/esr/exports/commodityCode/101/allCountries/marketYear/2024`, sent on 2026-10-25,
kept no answer: [1310a86] first held the note and has it measured the same day as that sample.

### The destination UNKNOWN

Destination 9990, `UNKNOWN`, comes in an every-country answer as a row like any country's.
Wheat white in market year 2027 is 385 records for 22 destinations over 20 weeks, a 9990
row in each week, a body of 108,343 bytes, 119,811 as a fixture. Wheat white in 2024 was
1,012 records for 22 destinations, a 9990 row in all 54 weeks, a body of 284,590 bytes,
312,360 as a fixture, over the fixtures' cap of 256 KiB.

Probe: 2026-10-28, `ESRData_GetAllCountriesData`; sample
`tests/fixtures/get_all_countries_data/wheat_white_2027.json`. The request for wheat white
in 2024, `GET /api/esr/exports/commodityCode/104/allCountries/marketYear/2024`, sent on
2026-10-28, the day of that recording, kept no answer.

### The release list

The release list holds one record per commodity, 44, each with `commodityCode`,
`marketYearStart`, `marketYearEnd`, `marketYear` and `releaseTimeStamp`. `marketYear` is
the commodity's current market year, named by the year it ends in: wheat white's 2027 runs
from 2026-06-01 to 2027-05-31. `releaseTimeStamp` carries no zone and prints two fractional
digits, and all 44 read `2026-10-22T08:30:42.67`. Market years differ per commodity and
start in June, August, September, October or January: wheat runs June to May, corn and
soybeans September to August, cotton August to July, and beef and pork the calendar year.

Probe: 2026-10-25, `ESRData_GetDataReleaseInfo`; sample
`tests/fixtures/get_data_release_info/all.json`.

## Empty answers

### An empty list for a code or a year without data

HTTP 200 with `[]` answers an unknown commodity (999), an unknown country (9999), a market
year far ahead (2099) and valid codes without exports (rye, 501, to every country in market
year 2024, and cattle hides cut into croupons, 1604, in 2025). An empty answer is no error,
and it cannot tell an unknown code from a known one without exports.

Probe: 2026-10-25 and 2026-12-04, `ESRData_GetCountryData` and
`ESRData_GetAllCountriesData`; samples
`tests/fixtures/get_country_data/unknown_commodity.json`,
`tests/fixtures/get_country_data/unknown_country.json`,
`tests/fixtures/get_country_data/year_2099.json`,
`tests/fixtures/get_all_countries_data/rye_2024.json` and
`tests/fixtures/get_all_countries_data/hides_1604_2025.json`, recorded 2026-12-04.

### A market year not yet released

Market year 2028 of wheat white to Canada answered HTTP 200 with `[]`, while wheat's
current market year was 2027, so a market year ESR has not released cannot be told from one
without exports.

Probe: 2026-10-28, `ESRData_GetCountryData`; the request
`GET /api/esr/exports/commodityCode/104/countryCode/1220/marketYear/2028`, one keyed call,
kept no answer.

### An empty list for one destination in a year after records begin

Market years 1998 and 1999 of wheat white to Canada answered HTTP 200 with `[]`, as a pair
without exports does, where market year 1900 answers HTTP 404 (below). Wheat white's
every-country form holds records in market year 1985, the first, and in 1993 and 2024, the
later years read, and the probe below takes the years between to hold records too, so an
empty list for one destination tells no more than that it had none.

Probe: 2026-10-25, `ESRData_GetCountryData`; the requests
`GET /api/esr/exports/commodityCode/104/countryCode/1220/marketYear/1998` and
`GET /api/esr/exports/commodityCode/104/countryCode/1220/marketYear/1999` kept no answer.

## Where ESR's data begins

### Wheat white, from June: records from market year 1985

Market year 1985 of Wheat - White (104), June 1984 to May 1985, is the first year that holds
records in the every-country form: 3 records for two destinations, in the weeks ending
1985-05-30 and 1985-06-06. Market year 1984 answers HTTP 200 with `[]`, as 1962, 1977, 1981
and 1983 do, and no year read answers HTTP 404. 1993 holds 795 records and 2024 1,012; the
bisection takes every year after 1985 to hold records, as those two do.

Probe: 2026-12-04, `ESRData_GetAllCountriesData`, the 8 requests of
`scripts/probe_first_years.py` for 104, market year 2024 and then 1962, 1993, 1977, 1985,
1981, 1983 and 1984, which kept no answer in the repository, the two around the first year
`GET /api/esr/exports/commodityCode/104/allCountries/marketYear/1985` and
`GET /api/esr/exports/commodityCode/104/allCountries/marketYear/1984`.

### All Upland Cotton, from August: records from market year 1985

Market year 1985 of All Upland Cotton (1404), August 1984 to July 1985, is the first year that
holds records in the every-country form: 47 records for 11 destinations, in 37 weeks from the
week ending 1984-11-22 to the week ending 1985-08-01. Market year 1984 answers HTTP 200 with
`[]`, as 1962, 1977, 1981 and 1983 do, and no year read answers HTTP 404. 1993 holds 3,107
records and 2024 1,775; the bisection takes every year after 1985 to hold records, as those
two do.

Probe: 2026-12-04, `ESRData_GetAllCountriesData`, the 8 requests of
`scripts/probe_first_years.py` for 1404, market year 2024 and then 1962, 1993, 1977, 1985,
1981, 1983 and 1984, which kept no answer in the repository, the two around the first year
`GET /api/esr/exports/commodityCode/1404/allCountries/marketYear/1985` and
`GET /api/esr/exports/commodityCode/1404/allCountries/marketYear/1984`.

### Corn, from September: records from market year 1985

Market year 1985 of Corn (401), September 1984 to August 1985, is the first year that holds
records in the every-country form: 11 records for two destinations, in 9 weeks from the week
ending 1985-07-11 to the week ending 1985-09-05. Market year 1984 answers HTTP 200 with `[]`,
as 1962, 1977, 1981 and 1983 do, and no year read answers HTTP 404. 1993 holds 3,568 records
and 2024 1,944; the bisection takes every year after 1985 to hold records, as those two do.

Probe: 2026-12-04, `ESRData_GetAllCountriesData`, the 8 requests of
`scripts/probe_first_years.py` for 401, market year 2024 and then 1962, 1993, 1977, 1985,
1981, 1983 and 1984, which kept no answer in the repository, the two around the first year
`GET /api/esr/exports/commodityCode/401/allCountries/marketYear/1985` and
`GET /api/esr/exports/commodityCode/401/allCountries/marketYear/1984`.

### Soybean cake & meal, from October: records from market year 1986

Market year 1986 of Soybean cake & meal (901), October 1985 to September 1986, is the first
year that holds records in the every-country form: 1,972 records for 54 destinations, in 51
weeks from the week ending 1985-10-17 to the week ending 1986-10-02. Market year 1985 answers
HTTP 200 with `[]`, as 1962 and 1977 do, and no year read answers HTTP 404. 1987 holds 2,648
records, 1989 1,965, 1993 2,743 and 2024 3,021; the bisection takes every year after 1986 to
hold records, as those four do.

Probe: 2026-12-04, `ESRData_GetAllCountriesData`, the 8 requests of
`scripts/probe_first_years.py` for 901, market year 2024 and then 1962, 1993, 1977, 1985,
1989, 1987 and 1986, which kept no answer in the repository, the two around the first year
`GET /api/esr/exports/commodityCode/901/allCountries/marketYear/1986` and
`GET /api/esr/exports/commodityCode/901/allCountries/marketYear/1985`.

### Cattle hides, from January: records from market year 1985

Market year 1985 of Cattle Hides - Whole - Excluding Wet Blues (1601), the calendar year 1985,
is the first year that holds records in the every-country form: 3 records for three
destinations, all in the week ending 1986-01-02, each with `nextMYOutstandingSales` and
`nextMYNetSales` its only quantities above zero. Market year 1984 answers HTTP 200 with `[]`, as 1962, 1977, 1981 and 1983 do, and no
year read answers HTTP 404. 1993 holds 1,216 records and 2024 913; the bisection takes every
year after 1985 to hold records, as those two do.

Probe: 2026-12-04, `ESRData_GetAllCountriesData`, the 8 requests of
`scripts/probe_first_years.py` for 1601, market year 2024 and then 1962, 1993, 1977, 1985,
1981, 1983 and 1984, which kept no answer in the repository, the two around the first year
`GET /api/esr/exports/commodityCode/1601/allCountries/marketYear/1985` and
`GET /api/esr/exports/commodityCode/1601/allCountries/marketYear/1984`.

## What FAS states of its data

These three notes hold what no page read states of ESR's data: which of the eight quantities
each field holds, whether FAS's weekly summary and ESR's data are released together, and the
zone of `releaseTimeStamp`. Each quotes what the pages read do state beside it, 7 CFR part 20
from the snapshot and FAS's program page from the maintainer's copy, and names them in its
last paragraph, `Observed:`, in place of an operation, with the three pages of FAS's weekly
export sales site that answered HTTP 404.

### The eight quantities

No page that the snapshot keeps names the eight quantities of an export record or says what
each holds, and no page of FAS's weekly export sales site answered a headless client. 7 CFR
part 20, the rule under which exporters report, states what an exporter reports each week for
each marketing year and destination (§ 20.6(a)(1)): the outstanding export sales of the
previous report, the new export sales made during the week, the purchases from foreign
sellers, the sales cancelled and the buy-back contracts made, the changes in destination and
in marketing year, the exports made against export sales during the week, and the outstanding
balance at the close of business. It defines the quantity of an outstanding export sale as
the quantity not yet exported under an export sale (§ 20.4(h)), and has an exporter move what
a sale has not exported by the end of its marketing year to the next marketing year on the
first report after that year begins (§ 20.6(h)). FAS's program page lists the commodities
whose sales exporters report each week and states that they report "any sales transaction
entered into with a buyer outside the United States", and that a daily report gives "the
quantity sold, the commodity type and class, the marketing year of the shipment, and the
ultimate destination". Neither the rule nor the page names any of the eight fields, and which
of these each field holds is stated by no page read. The page links "More About the Export
Sales Reporting Program", which was not saved, and so not read.

Observed: 2026-12-04, the rule as the snapshot of that day keeps it,
`docs/upstream/pages/cfr-7-part-20.xml`, its §§ 20.4 and 20.6; FAS's program page,
https://www.fas.usda.gov/programs/export-sales-reporting-program, as the maintainer saved it
in a browser that day, sha256
`04d3dd388b1023f94cf995353ae2e4d25efaa2488d47bc1c9f57b4eb26427848`, which the repository does
not keep; and three pages of FAS's weekly export sales site, each requested once that day by
`scripts/probe_pages.py`, which answered HTTP 404 with an empty body:
https://apps.fas.usda.gov/export-sales/, https://apps.fas.usda.gov/export-sales/highlite.htm
and https://apps.fas.usda.gov/EsrQuery/Definitions.htm.

### The weekly release

The rule has an exporter report each week the export sales made in the seven days ending the
preceding Thursday at midnight, to be received by FAS no later than 11:59 p.m. eastern time on
Monday, or on Tuesday where Friday or Monday is a national holiday (§ 20.6(k)(2)), and FAS
compiles and publishes the weekly reports each week following the week of reporting (§ 20.7).
It names no day or hour for the publication. FAS's program page names both: "The weekly
reporting period runs Friday through Thursday and exporters must report no later than 11:59
p.m. ET the following Monday. FAS publishes a weekly summary of export sales activity every
Thursday at 8:30 a.m. ET, unless a change is announced. If the preceding Friday or Monday is a
national holiday, the reporting deadline moves to Tuesday and the weekly summary is published
Friday." Every record of the recordings and of the probe of where ESR's data begins ends its
week on a Thursday, its `weekEndingDate`, from 1984-11-22 to 2025-01-02 in the probe's 26,743
records. The release list of 2026-10-25 reads `2026-10-22T08:30:42.67` in each of its 44
records' `releaseTimeStamp`, and 2026-10-22 is a Thursday. That the weekly summary and ESR's
data are released together is stated by no page read.

Observed: 2026-12-04, the rule as the snapshot of that day keeps it,
`docs/upstream/pages/cfr-7-part-20.xml`, its §§ 20.6(k)(2) and 20.7; FAS's program page,
https://www.fas.usda.gov/programs/export-sales-reporting-program, as the maintainer saved it
in a browser that day, sha256
`04d3dd388b1023f94cf995353ae2e4d25efaa2488d47bc1c9f57b4eb26427848`, which the repository does
not keep; the three pages of FAS's weekly export sales site above, HTTP 404; the 40 answers of `scripts/probe_first_years.py` on
that day, `GET /api/esr/exports/commodityCode/104/allCountries/marketYear/2024` the first, which
kept no answer in the repository; and the recordings of 2026-10-25 and
2026-10-28, `tests/fixtures/get_data_release_info/all.json`,
`tests/fixtures/get_country_data/wheat_white_canada_2024.json`,
`tests/fixtures/get_country_data/wheat_white_canada_2023.json`,
`tests/fixtures/get_all_countries_data/cottonseed_2024.json` and
`tests/fixtures/get_all_countries_data/wheat_white_2027.json`.

### The zone of `releaseTimeStamp`

No page that the snapshot keeps states the zone of `releaseTimeStamp`, and no page of FAS's
weekly export sales site answered a headless client. The rule names eastern time for the
exporters' deadlines, 11:59 p.m. on Monday for the weekly report and 5:00 p.m. for the
monthly one (§ 20.6(k)(2)), for the daily reports' publication at 9 a.m. on the next business
day (§ 20.7), and as E.s.t. for the daily reports' deadline (§ 20.11(a)). It names none for
the weekly publication. FAS's program page names eastern time for the weekly publication,
"every Thursday at 8:30 a.m. ET", and for the daily reports, due "By 3 p.m. ET on the business
day following the transaction" and published "on the subsequent business day at 9 a.m. ET",
but it names no field of ESR's API, `releaseTimeStamp` among them. The release list of
2026-10-25 reads `2026-10-22T08:30:42.67` in `releaseTimeStamp`, 08:30 on a Thursday, the
page's day and hour of the weekly publication if the stamp is read in eastern time. That the
stamp is in eastern time rests on this match alone: no page read states it.

Observed: 2026-12-04, the rule as the snapshot of that day keeps it,
`docs/upstream/pages/cfr-7-part-20.xml`, its §§ 20.6(k)(2), 20.7 and 20.11(a); FAS's program
page, https://www.fas.usda.gov/programs/export-sales-reporting-program, as the maintainer
saved it in a browser that day, sha256
`04d3dd388b1023f94cf995353ae2e4d25efaa2488d47bc1c9f57b4eb26427848`, which the repository does
not keep; the three pages of FAS's weekly export sales site above, HTTP 404; and the
recording of 2026-10-25, `tests/fixtures/get_data_release_info/all.json`.

## Refusals

### Market year 1900: HTTP 404 with an empty body

Market year 1900 answers HTTP 404 with an empty `text/plain` body on both exports forms, to
one country and to every country.

Probe: 2026-10-25 and 2026-10-28, `ESRData_GetCountryData` and
`ESRData_GetAllCountriesData`; samples `tests/fixtures/get_country_data/year_1900.json`,
recorded 2026-10-25, and `tests/fixtures/get_all_countries_data/year_1900.json`, recorded
2026-10-28.

### A path value that is not an integer: HTTP 400

A path value that is not an integer, `commodityCode/abc`, answers HTTP 400 with
`{"message":"The request is invalid."}`.

Probe: 2026-10-25, `ESRData_GetCountryData`; sample
`tests/fixtures/get_country_data/not_an_integer.json`.

### An invalid key: HTTP 403 without the quota headers

api.data.gov answers a key it does not know with HTTP 403 and
`{"error": {"code": "API_KEY_INVALID", ...}}`, without the `x-ratelimit-limit` and
`x-ratelimit-remaining` headers that every other recording carries.

Probe: 2026-10-25, `ESRData_GetCommodities` with a bogus key; sample
`tests/fixtures/get_commodities/invalid_key.json`.

[1310a86]: https://github.com/xippios/sdk-usda-esr/commit/1310a864cf213359607c403a8605761e776f4874
