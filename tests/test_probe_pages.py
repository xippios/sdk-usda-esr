"""``scripts/probe_pages.py`` offline: its pages, its limit, its run, its stops and its reading.

The script reads, once each and without a key, the text of 7 CFR part 20 and three pages of
FAS's weekly export sales site, for what ESR's quantities mean, when ESR releases and in which
zone (https://github.com/xippios/sdk-usda-esr/issues/26). These tests send nothing upstream: the
run is answered from memory, and the reading is held on texts the tests write.
"""

import hashlib
import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from urllib.parse import urlsplit

import httpx
import pytest
import respx
from xippios.core.testing import FixtureResponse, fixture_path, load_fixture

from xippios.usda.esr._version import __version__

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "probe_pages.py"
FIXTURES = ROOT / "tests" / "fixtures"
ESR_CLIENT = f"xippios-usda-esr/{__version__} (+https://github.com/xippios)"
"""The User-Agent of this package's client, in core's one format (conventions §6)."""


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("probe_pages", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["probe_pages"] = module
    spec.loader.exec_module(module)
    return module


probe = load_script()
URLS = [page.url for page in probe.PAGES]


def test_a_run_reads_four_pages_of_two_hosts_once_each() -> None:
    """7 CFR part 20 and three pages of FAS's weekly export sales site: 4 requests, each sent
    once by core's ``send_once``, so 4 attempts."""
    assert probe.LIMIT == len(probe.PAGES) == 4
    assert len(set(URLS)) == 4
    assert len({page.name for page in probe.PAGES}) == 4
    assert {urlsplit(url).scheme for url in URLS} == {"https"}
    assert [urlsplit(url).hostname for url in URLS] == [
        "www.ecfr.gov",
        *["apps.fas.usda.gov"] * 3,
    ]
    assert URLS[0].endswith("/title-7.xml?part=20")
    assert probe.PACE.per_minute == 30, "one request every two seconds"


# The run, answered from memory.


def recorded(wrapper: str, case: str) -> FixtureResponse:
    return load_fixture(fixture_path(FIXTURES, wrapper, case)).response


LISTED = recorded("get_commodities", "all")
"""ESR's commodities, HTTP 200 with a JSON list."""
MISSING = recorded("get_country_data", "year_1900")
"""Market year 1900: HTTP 404 with an empty body."""


class Pages:
    """The four pages answered from memory, every URL requested in order.

    NOT RECORDED at these URLs: each page is answered with a recording of ESR's API, its
    commodities' 200 and, at the weekly highlights, the empty 404 of market year 1900, since
    each test asserts only what was sent, what was kept and that the run goes on past an error
    (conventions §10, kind 3).
    """

    def __init__(self, router: respx.MockRouter) -> None:
        self.sent: list[str] = []
        self.moved: str | None = None
        self.breaks: str | None = None
        for host in ("https://www.ecfr.gov/", "https://apps.fas.usda.gov/"):
            router.get(url__startswith=host).mock(side_effect=self.answer)

    def answer(self, request: httpx.Request) -> httpx.Response:
        """The answer to ``request`` (conventions §10, kind 3)."""
        url = str(request.url)
        self.sent.append(url)
        if url == self.breaks:
            raise httpx.ConnectError("connection refused", request=request)
        if url == self.moved:
            # NOT RECORDED: the recorded empty 404 of market year 1900 served at 301 with a
            # Location, a form these pages were not seen to send (conventions §10, kind 4).
            headers = [*MISSING.headers, ("location", f"{url}moved/")]
            return httpx.Response(301, headers=headers, content=MISSING.content)
        chosen = MISSING if url.endswith("/highlite.htm") else LISTED
        return httpx.Response(chosen.status, headers=chosen.headers, content=chosen.content)


@pytest.fixture
def pages(respx_mock: respx.MockRouter) -> Pages:
    """The pages answered from memory by two recordings (conventions §10, kind 3)."""
    return Pages(respx_mock)


def test_a_run_reads_each_page_once_without_a_key(
    pages: Pages,
    respx_mock: respx.MockRouter,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Four requests, one a page in the order of ``PAGES``, each with this package's
    User-Agent and no key, and a 404 kept like any answer, after which the run goes on."""
    assert probe.main(["--keep", str(tmp_path)]) == 0
    assert pages.sent == URLS
    assert {call.request.headers["user-agent"] for call in respx_mock.calls} == {ESR_CLIENT}
    assert not any("x-api-key" in call.request.headers for call in respx_mock.calls)
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == (
        "sending at most 4 requests without a key to www.ecfr.gov and apps.fas.usda.gov, each "
        "once: 4 attempts at most"
    )
    assert f"{URLS[2]}: HTTP 404, text/plain; charset=utf-8, 0 bytes" in lines
    after = lines[lines.index(f"{URLS[2]}: HTTP 404, text/plain; charset=utf-8, 0 bytes") + 1]
    assert after.startswith(f"{URLS[3]}: HTTP 200"), "an error's page is not read"
    assert lines[-1] == "sent 4 requests"


def test_every_answer_is_kept_as_it_came(pages: Pages, tmp_path: Path) -> None:
    """A file under the page's name and a line of the manifest for each page, in order."""
    assert probe.main(["--keep", str(tmp_path)]) == 0
    manifest = (tmp_path / "manifest.tsv").read_text(encoding="utf-8").splitlines()
    assert [line.split("\t")[:3] for line in manifest] == [
        [page.name, page.url, "404" if page.url.endswith("/highlite.htm") else "200"]
        for page in probe.PAGES
    ]
    for line in manifest:
        name, _url, _status, _media, size, digest, came = line.split("\t")
        content = (tmp_path / name).read_bytes()
        assert (size, digest) == (str(len(content)), hashlib.sha256(content).hexdigest())
        assert came.endswith("Z")


def test_a_redirect_is_not_followed_and_the_run_goes_on(
    pages: Pages, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Core's ``send_once`` refuses a 3xx after its one request; the line names it, nothing
    is kept of it, and the next page is read (conventions §10, kind 4)."""
    pages.moved = URLS[1]
    assert probe.main(["--keep", str(tmp_path)]) == 0
    assert pages.sent == URLS, "the redirect's target is not requested"
    lines = capsys.readouterr().out.splitlines()
    (line,) = [line for line in lines if line.startswith(f"{URLS[1]}: ")]
    assert line.startswith(f"{URLS[1]}: not kept, ")
    assert "301" in line
    assert not (tmp_path / probe.PAGES[1].name).exists()
    assert len((tmp_path / "manifest.tsv").read_text(encoding="utf-8").splitlines()) == 3


def test_a_run_stops_at_a_request_that_fails_in_transit(
    pages: Pages, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nothing is sent after it, what came before stays, and the folder is refused to a second
    run, which sends nothing."""
    pages.breaks = URLS[1]
    assert probe.main(["--keep", str(tmp_path)]) == 1
    assert pages.sent == URLS[:2]
    assert capsys.readouterr().out.splitlines()[-1].startswith("stopped after 2 requests: ")
    assert len((tmp_path / "manifest.tsv").read_text(encoding="utf-8").splitlines()) == 1
    with pytest.raises(SystemExit, match="holds a run already; nothing was sent"):
        probe.main(["--keep", str(tmp_path)])
    assert pages.sent == URLS[:2], "a run that stopped is not sent again"


def test_a_run_never_passes_its_limit(
    pages: Pages,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The limit is checked before each request."""
    monkeypatch.setattr(probe, "LIMIT", 2)
    assert probe.main(["--keep", str(tmp_path)]) == 1
    assert pages.sent == URLS[:2]
    last = capsys.readouterr().out.splitlines()[-1]
    assert last == "stopped after 2 requests: the limit of 2 requests, 2 sent"


# The reading.


PAGE = b"""<html><head><title>Export Sales</title><style>p { color: red }</style>
<script>var released = "Thursday";</script></head>
<body><h1>U.S. Export Sales</h1>
<p>Net sales are gross new sales less cancellations. Outstanding sales are sales not yet
exported. The report is released on Thursday at 8:30 a.m. Eastern Time.</p>
<p>Weekly exports are shipments in the reporting week. Accumulated exports add them up.
Net sales for the next marketing year are reported apart. Total commitments are exports and
outstanding sales, as the <a href="/definitions">definitions</a> say.</p></body></html>"""
"""A page in the shape of FAS's pages. It is an input of the test, not an answer from USDA FAS."""


def test_the_text_of_a_page_is_a_line_for_each_block_without_scripts_and_styles() -> None:
    """A heading is a line of its own, a link stays inside its line, and a paragraph's white
    space is collapsed. The page is an input of the test, not an answer from USDA FAS."""
    assert probe.text_of(PAGE).splitlines() == [
        "Export Sales",
        "U.S. Export Sales",
        "Net sales are gross new sales less cancellations. Outstanding sales are sales not yet "
        "exported. The report is released on Thursday at 8:30 a.m. Eastern Time.",
        "Weekly exports are shipments in the reporting week. Accumulated exports add them up. "
        "Net sales for the next marketing year are reported apart. Total commitments are exports "
        "and outstanding sales, as the definitions say.",
    ]


def test_the_reading_names_the_sentences_of_each_fact() -> None:
    """At most three sentences a fact, in the page's order, each cut to its width; a fact that
    no sentence names has none. The texts are inputs of the test, not answers from USDA FAS."""
    found = probe.sentences_naming(probe.text_of(PAGE))
    assert found["quantities"] == [
        "Net sales are gross new sales less cancellations.",
        "Outstanding sales are sales not yet exported.",
        "Weekly exports are shipments in the reporting week.",
    ]
    assert found["release day"] == ["The report is released on Thursday at 8:30 a.m. Eastern Time."]
    assert found["time zone"] == found["release day"]
    long = "Net sales " + "x" * 300 + "."
    assert probe.sentences_naming(long)["quantities"] == [long[: probe.WIDTH - 3] + "..."]
    assert probe.sentences_naming("Nothing here.") == {
        "quantities": [],
        "release day": [],
        "time zone": [],
    }
