"""Read the pages that may state what ESR's quantities mean, when ESR releases, and in which zone.

No page of the snapshot says what the eight quantities of an export record mean, on which day
ESR releases its weekly data, or in which time zone ``releaseTimeStamp`` stands
(https://github.com/xippios/sdk-usda-esr/issues/26). The program page answers 403 to headless
clients (``docs/upstream/FETCHED.md``), so one run reads, once each, the four pages of
``PAGES``: the text of 7 CFR part 20, Export Sales Reporting Requirements, from the eCFR's
versioner, and three pages of FAS's weekly export sales site, its front page, its weekly
highlights and the definitions of the ESR query.

That is ``LIMIT``, 4 requests without a key, to two hosts, www.ecfr.gov and apps.fas.usda.gov.
Each is sent by core's ``send_once`` through a client of this package's name that holds no key,
paced one request every two seconds, as the snapshot's capture paces its pages: once, never
retried, and no redirect followed (sdk-core ADR-0066, decision 3). So a run makes at most 4
attempts. A page answered with an error is kept as that answer. A redirect is not kept:
``send_once`` refuses it after the request, and the page's line names its status. Either way
the run goes on to the next page, since one page's answer says nothing of another's.

The run records no fixture and writes nothing under ``docs/upstream/``. ``--keep DIR`` runs it
once: each answer is written to DIR as it arrives, under the page's name, with its line in
``manifest.tsv``: the name, the URL, the status, the content type, the bytes, the sha256 and the
UTC time it came. For each page it prints the sentences of its text that name a quantity, a
release day or a time zone, at most three of each (``FACTS``), as a guide to the page, which a
reader reads whole before a note says what it states. The run stops at a request that fails in
transit and is not sent again: a folder that holds a manifest is refused. Run from the
repository root::

    uv run python scripts/probe_pages.py --keep .local/probe-pages
"""

import argparse
import dataclasses
import hashlib
import re
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path

from xippios.core import AsyncClient, ClientConfig, RateLimit, XippiosError
from xippios.core.testing import send_once

from xippios.usda.esr._client import SOURCE
from xippios.usda.esr._version import __version__


@dataclasses.dataclass(frozen=True)
class Page:
    """One page a run reads.

    Attributes:
        name: The file its answer is kept in, e.g. ``"definitions.html"``.
        url: Its URL.
        what: What it is read for.
    """

    name: str
    url: str
    what: str


PAGES = (
    Page(
        "cfr-7-part-20.xml",
        "https://www.ecfr.gov/api/versioner/v1/full/2026-06-01/title-7.xml?part=20",
        "the rule's own terms: the reporting week and what an export sale and its sales are",
    ),
    Page(
        "export-sales.html",
        "https://apps.fas.usda.gov/export-sales/",
        "the site's front page: the day of the next weekly release",
    ),
    Page(
        "highlights.html",
        "https://apps.fas.usda.gov/export-sales/highlite.htm",
        "the weekly highlights: the week reported and when it was released",
    ),
    Page(
        "definitions.html",
        "https://apps.fas.usda.gov/EsrQuery/Definitions.htm",
        "the definitions of the ESR query: what each quantity means",
    ),
)
"""The pages a run reads, each once, in this order."""

LIMIT = 4
"""The most requests a run sends, one for each page."""

PACE = RateLimit(per_minute=30, burst=1)
"""One request every two seconds, the pace of the snapshot's capture."""

FACTS = {
    "quantities": re.compile(
        r"weekly exports|accumulated exports|outstanding sales|gross (?:new )?sales|net sales"
        r"|total commitments?|next (?:marketing|market) year",
        re.IGNORECASE,
    ),
    "release day": re.compile(r"\bThursdays?\b|\breleased?\b|\b8:30\b", re.IGNORECASE),
    "time zone": re.compile(r"\bEastern\b|\bCentral\b|\b(?:ET|EST|EDT|CT|CST|CDT)\b"),
}
"""What a sentence names for each of the three facts."""

SHOWN = 3
"""The most sentences a page's line shows for one fact."""

WIDTH = 240
"""The most characters of a sentence shown, the rest cut."""


class Stop(Exception):
    """The run ends here: its limit."""


SKIPPED = frozenset({"script", "style"})
"""The elements whose content is no text of the page."""

INLINE = frozenset(
    {"a", "abbr", "b", "code", "e", "em", "font", "i", "small", "span", "strong", "sub", "sup", "u"}
)
"""The elements that stand inside a line of text; every other element ends a line, so that a
heading or a cell is no part of the sentence after it. ``e`` is the eCFR's emphasis."""

SENTENCE_END = re.compile(r"\n|(?<!a\.m\.)(?<!p\.m\.)(?<!U\.S\.)(?<=[.!?])\s+")
"""Where a sentence ends: at a line's end, or after a full stop, a question or an exclamation
mark followed by white space, but for those of ``a.m.``, ``p.m.`` and ``U.S.``."""


class _Text(HTMLParser):
    """The text of an HTML or XML page, a line for each block, without scripts and styles."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[list[str]] = [[]]
        self.skipping = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in SKIPPED:
            self.skipping += 1
        elif tag not in INLINE:
            self.blocks.append([])

    def handle_endtag(self, tag: str) -> None:
        if tag in SKIPPED:
            self.skipping = max(0, self.skipping - 1)
        elif tag not in INLINE:
            self.blocks.append([])

    def handle_data(self, data: str) -> None:
        if not self.skipping:
            self.blocks[-1].append(data)


def text_of(content: bytes) -> str:
    """The page's text, a line for each block, its tags left out and its white space collapsed."""
    parser = _Text()
    parser.feed(content.decode("utf-8", errors="replace"))
    parser.close()
    lines = (" ".join(" ".join(block).split()) for block in parser.blocks)
    return "\n".join(line for line in lines if line)


def sentences_naming(text: str) -> dict[str, list[str]]:
    """For each fact of ``FACTS``, the first ``SHOWN`` sentences of ``text`` that name it."""
    sentences = SENTENCE_END.split(text)
    found: dict[str, list[str]] = {}
    for fact, pattern in FACTS.items():
        named = [sentence for sentence in sentences if pattern.search(sentence)]
        found[fact] = [
            sentence if len(sentence) <= WIDTH else sentence[: WIDTH - 3] + "..."
            for sentence in named[:SHOWN]
        ]
    return found


def say(line: str) -> None:
    """Print the line at once, so that a run that stops leaves what it read."""
    print(line, flush=True)  # noqa: T201


def built() -> AsyncClient:
    """A client named as this package's is, holding no key, at the pace of ``PACE``."""
    config = ClientConfig(
        source=SOURCE,
        version=__version__,
        base_url="https://apps.fas.usda.gov",
        rate_limit=PACE,
    )
    return AsyncClient(config)


class Run:
    """One networked run: its folder, its client, and the requests it has sent.

    Attributes:
        directory: Where each answer is written as it arrives.
        client: The client that sends each page's request, holding no key.
        sent: The requests sent so far.
    """

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.client = built()
        self.sent = 0

    def read(self, page: Page) -> None:
        """Send the page's request once, keep its answer and print what its text names.

        A redirect is not followed and its answer is not kept: core's ``send_once`` refuses it
        after the request, naming its status, and the line says so.
        """
        if self.sent >= LIMIT:
            raise Stop(f"the limit of {LIMIT} requests, {self.sent} sent")
        self.sent += 1
        try:
            response = send_once(self.client, page.url, auth=None)
        except ValueError as refused:
            say(f"{page.url}: not kept, {refused}")
            return
        came = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        content = response.content
        media = response.headers.get("content-type", "") or "-"
        (self.directory / page.name).write_bytes(content)
        row = (
            page.name,
            page.url,
            response.status_code,
            media,
            len(content),
            hashlib.sha256(content).hexdigest(),
            came,
        )
        with (self.directory / "manifest.tsv").open("a", encoding="utf-8") as manifest:
            manifest.write("\t".join(str(value) for value in row) + "\n")
        say(f"{page.url}: HTTP {response.status_code}, {media}, {len(content)} bytes")
        if response.status_code != 200:
            return
        for fact, sentences in sentences_naming(text_of(content)).items():
            if not sentences:
                say(f"  {fact}: no sentence names it")
            for sentence in sentences:
                say(f"  {fact}: {sentence}")


def main(argv: Sequence[str] | None = None) -> int:
    """Run once, keeping every answer in the folder ``--keep`` names; a line each."""
    parser = argparse.ArgumentParser(description="Read the pages that may state ESR's facts.")
    parser.add_argument(
        "--keep", type=Path, required=True, help="run once, keeping every answer in this folder"
    )
    args = parser.parse_args(argv)
    args.keep.mkdir(parents=True, exist_ok=True)
    try:
        (args.keep / "manifest.tsv").touch(exist_ok=False)
    except FileExistsError:
        raise SystemExit(f"{args.keep} holds a run already; nothing was sent") from None
    say(
        f"sending at most {LIMIT} requests without a key to www.ecfr.gov and "
        f"apps.fas.usda.gov, each once: {LIMIT} attempts at most"
    )
    run = Run(args.keep)
    try:
        for page in PAGES:
            run.read(page)
    except (Stop, XippiosError) as error:
        say(f"stopped after {run.sent} requests: {error}")
        return 1
    say(f"sent {run.sent} requests")
    return 0


if __name__ == "__main__":
    sys.exit(main())
