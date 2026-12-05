# Layout

The files that every source of the family holds are laid out once, in the tree of
sdk-template's README,
[What gets generated](https://github.com/xippios/sdk-template/blob/main/README.md#what-gets-generated).
This file holds what `xippios-usda-esr` adds to that tree, a module, a task file, a
script or a test of its own, each with what it holds, and the change that adds one updates it.

The import path is `xippios.usda.esr` (sdk-core ADR-0006); `src/xippios/` is a
namespace package, and so is `src/xippios/usda/`, the provider level.
Where the API's operation ids repeat across its services, `api/` keeps one module per service
instead, named after the service, and this file says so (conventions §2).

```
src/xippios/usda/esr/
  _client.py       also DATA_PATH, the two exports paths, and the gateway of
                   xippios.usda.fas, whose policy keeps the key's quota
  api/             one module per upstream operation, named after it in snake case without
                   the ESRData_ prefix: get_commodities, get_countries, get_regions,
                   get_units_of_measure, get_data_release_info, get_country_data and
                   get_all_countries_data; each returns core's Answer
  params.py        also COMMODITIES, COUNTRIES, REGIONS and UNITS, the packaged lists that a
                   check or a name reads, and the market year's checks
  enums.py         IntEnum UnitId from the packaged unitsOfMeasure; never edited by hand
  reference/       commodities, countries, regions and unitsOfMeasure as packaged
scripts/
  probe_first_years.py  one run of at most 40 requests with the key, each sent once through
                   the package's client: market year 2024 of the every-country form for one
                   commodity of each month in which market years start, then a bisection of
                   the years down to 1900; it keeps every answer but a redirect's, at which it
                   stops, records no fixture and prints each group's first year with records
                   and last year without
  probe_pages.py   one run of 4 requests without a key, each sent once: the text of 7 CFR part
                   20 and three pages of FAS's weekly export sales site; it keeps every
                   answer but a redirect's, which its line names, writes nothing under
                   docs/upstream/ and prints the sentences that name a quantity, a release
                   day or a time zone
tests/
  conftest.py      also assert_fields_read, the check that each field name of an answer's
                   records is one its model reads, failing with the names alone, which the
                   live run and test_api.py share
  test_lists.py    the list tasks answer the recorded lists from the package, without a call
  test_series.py   the weekly series replays the recorded exports answers: order only
  test_api.py      replay tests for the endpoint wrappers, and the check of field names on
                   each operation's recording, as it stands and with one field added
  test_client.py   wiring, classify on recorded error bodies, the gateway's quota policy on
                   a 429, core's response cache
  test_params.py   packaged lists, the enum, the code and year checks, the reference script
  test_refresh_upstream.py  the snapshot script's own pages, notes and paragraph on the
                   kit of the FAS portal, offline
  test_observed.py docs/upstream/OBSERVED.md as committed: each note's probe, its files
  test_probe_first_years.py  probe_first_years.py's limit, its bisection, its run answered
                   from memory and its stops, offline
  test_probe_pages.py  probe_pages.py's pages, its limit, its run answered from memory, its
                   stops and its reading, offline
  test_readme.py   README.md's scope against the snapshot: each documented parameter a
                   task takes or the README names, and each format besides JSON named
docs/
  upstream/        also OBSERVED.md, the notes by hand on what ESR does but never documents,
                   openapi/, the ESR parts of the portal's and the backend's documents, and
                   pages/cfr-7-part-20.xml, the rule under which exporters report, as the
                   eCFR serves it
```
