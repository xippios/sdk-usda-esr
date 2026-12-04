"""Find the first market year with records for each group of commodities that share a market year.

No page of the snapshot says where ESR's data begins
(https://github.com/xippios/sdk-usda-esr/issues/22). Before the run of 2026-12-04,
``docs/upstream/OBSERVED.md`` held three years of one destination, and its notes under "Where
ESR's data begins" come from that run. ESR's commodities start their market years in five
months, as ``marketYearStart`` in the release list reads: June, August, September, October and
January. One run reads one commodity of each, ``GROUPS``: Wheat - White (104), All Upland
Cotton (1404), Corn (401), Soybean cake & meal (901) and Cattle Hides - Whole - Excluding Wet
Blues (1601).

For each it asks the every-country form, ``ESRData_GetAllCountriesData``, first for market year
2024 (``HIGH``). Where that holds records, it bisects the years between 1900 (``LOW``) and 2024.
1900 is not sent: ESR answered it with HTTP 404 and an empty body on both forms (the recordings
``year_1900``). A year with records moves the upper end down to it, and a year answered with
``[]`` or with that empty 404 moves the lower end up, until the two ends are neighbours: the
first year with records and the last year without. The 124 years from 1901 to 2024 take 7
requests (``STEPS``). A group whose 2024 holds no records ends at that one request. The
bisection holds where every year from the first with records on holds records too, and the line
it prints for each answer lets a reader check the years it read.

That is ``LIMIT``, 40 requests with the key in ``DATA_GOV_API_KEY``, which the run checks
before each request and never passes. Each goes through this package's client, with its key,
its pace of one request a second and the gateway's quota policy, and is sent by core's
``send_once``: once, never retried, never answered from the cache and never stored in it
(sdk-core ADR-0066, decision 3). So a run makes at most 40 attempts.

The run records no fixture. ``--keep DIR`` runs it once: each answer is written to DIR as it
arrives, as ``<code>_<year>.json``, with its line in ``manifest.tsv``: the code, the year, the
path, the status, the content type, the bytes, the sha256, the records and the UTC time it came.
A redirect is not kept: ``send_once`` refuses it after the request, and the run stops naming
it. The run stops at the first answer that is neither records, ``[]`` nor the empty 404, and at
the limit, and is not sent again: a folder that holds a manifest is refused. Run from the
repository root, with the key in the environment::

    uv run python scripts/probe_first_years.py --keep .local/probe-first-years
"""

import argparse
import dataclasses
import hashlib
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

import httpx
from xippios.core import XippiosError
from xippios.core.testing import send_once

from xippios.usda.esr._client import client
from xippios.usda.esr.params import COMMODITIES, validate_commodity_code, validate_market_year


@dataclasses.dataclass(frozen=True)
class Group:
    """The commodity a run reads for one month in which market years start.

    Attributes:
        code: The ``commodityCode``, e.g. ``104``.
        starts: The month in which its market years start, as ``marketYearStart`` reads,
            e.g. ``"June"``.
    """

    code: int
    starts: str


GROUPS = (
    Group(104, "June"),
    Group(1404, "August"),
    Group(401, "September"),
    Group(901, "October"),
    Group(1601, "January"),
)
"""One commodity of each month in which ESR's market years start, as the release list of
2026-10-25 groups them: 13 start in June, 13 in August, 3 in September, 5 in October and 10 in
January."""

LOW = 1900
"""The lower end, not sent: ESR answered market year 1900 with HTTP 404 and an empty body."""

HIGH = 2024
"""The upper end, sent first for each group: market year 2024 of the every-country form."""

STEPS = (HIGH - LOW - 1).bit_length()
"""The most requests a bisection sends, 7: the years from 1901 to 2024 are 124, under 2**7."""

LIMIT = 40
"""The most requests a run sends, each once: 2024 and seven more for each of the five groups."""

PATH = "/api/esr/exports/commodityCode/{code}/allCountries/marketYear/{year}"
"""The path of ``ESRData_GetAllCountriesData``, as ``api.get_all_countries_data`` builds it."""


class Stop(Exception):
    """The run ends here: its limit, or an answer that is none of the three it reads."""


@dataclasses.dataclass(frozen=True)
class Outcome:
    """What one answer says of its year.

    Attributes:
        records: How many records it holds; ``0`` for ``[]`` and for the empty 404.
        answer: The answer in words, e.g. ``"HTTP 200 with []"``.
    """

    records: int
    answer: str


Read = Callable[[int], Outcome]
"""How a bisection reads a year: one request, its outcome."""


def outcome_of(response: httpx.Response) -> Outcome:
    """Records, ``[]`` or ESR's empty 404, else ``Stop`` naming the status and content type.

    A body is read only where the status is 200, as a JSON list; its first week is named
    where it holds records.
    """
    status, media = response.status_code, response.headers.get("content-type", "")
    if status == 404 and not response.content.strip():
        return Outcome(0, "HTTP 404 with an empty body")
    if status == 200:
        try:
            records = response.json()
        except ValueError:
            records = None
        if isinstance(records, list):
            if not records:
                return Outcome(0, "HTTP 200 with []")
            weeks = sorted(
                str(row.get("weekEndingDate", ""))[:10] for row in records if isinstance(row, dict)
            )
            first = f" from {weeks[0]}" if weeks else ""
            return Outcome(len(records), f"HTTP 200 with {len(records)} records{first}")
    raise Stop(f"{response.request.url.path} answered HTTP {status} ({media or 'no type'})")


def bisect(read: Read, top: Outcome) -> tuple[int, Outcome | None, int, Outcome]:
    """The last year without records and the first with them, between ``LOW`` and ``HIGH``.

    ``HIGH`` holds records, ``top`` its outcome, and ``LOW`` is taken to hold none, so
    ``read`` is asked for the year in the middle of the two ends until they are neighbours:
    at most ``STEPS`` times.

    Returns:
        The last year without records and its outcome, ``None`` where it is ``LOW``, which is
        never read; then the first year with records and its outcome.
    """
    low, high = LOW, HIGH
    found = {HIGH: top}
    while high - low > 1:
        year = (low + high) // 2
        found[year] = read(year)
        if found[year].records:
            high = year
        else:
            low = year
    return low, found.get(low), high, found[high]


def say(line: str) -> None:
    """Print the line at once, so that a run that stops leaves what it read."""
    print(line, flush=True)  # noqa: T201


class Run:
    """One networked run: its folder, and the requests it has sent.

    Attributes:
        directory: Where each answer is written as it arrives.
        sent: The requests sent so far.
    """

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.sent = 0

    def read(self, code: int, year: int) -> Outcome:
        """Send the request for ``code`` and ``year`` once, keep its answer, and read it.

        The limit is checked before the request, and the answer is kept before it is read,
        so that one the run stops at stays on disk.
        """
        if self.sent >= LIMIT:
            raise Stop(f"the limit of {LIMIT} requests, {self.sent} sent")
        path = PATH.format(code=validate_commodity_code(code), year=validate_market_year(year))
        self.sent += 1
        response = send_once(client, path)
        came = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        content = response.content
        (self.directory / f"{code}_{year}.json").write_bytes(content)
        stop: Stop | None = None
        try:
            outcome = outcome_of(response)
        except Stop as error:
            outcome, stop = Outcome(0, ""), error
        row = (
            code,
            year,
            path,
            response.status_code,
            response.headers.get("content-type", "") or "-",
            len(content),
            hashlib.sha256(content).hexdigest(),
            "-" if stop is not None else outcome.records,
            came,
        )
        with (self.directory / "manifest.tsv").open("a", encoding="utf-8") as manifest:
            manifest.write("\t".join(str(value) for value in row) + "\n")
        if stop is not None:
            raise stop
        say(f"{code} {year}: {outcome.answer}")
        return outcome

    def group(self, group: Group) -> str:
        """The line of one group: where its records begin, or that 2024 holds none."""
        name = f"{group.code} {COMMODITIES.name_of(group.code)}, from {group.starts}"
        latest = self.read(group.code, HIGH)
        if not latest.records:
            return f"{name}: {HIGH} holds no records ({latest.answer}), so no year is bisected"
        last, before, first, after = bisect(lambda year: self.read(group.code, year), latest)
        without = "not sent, the lower end" if before is None else before.answer
        return (
            f"{name}: the first year with records is {first} ({after.answer}), "
            f"the last without {last} ({without})"
        )

    def whole(self) -> list[str]:
        """Each group in turn, its line kept for the end."""
        return [self.group(group) for group in GROUPS]


def main(argv: Sequence[str] | None = None) -> int:
    """Run once, keeping every answer in the folder ``--keep`` names; a line each."""
    parser = argparse.ArgumentParser(description="Find where ESR's records begin.")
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
        f"sending at most {LIMIT} requests with the key to {client.config.base_url} through "
        f"xippios-usda-esr's client, each once: {LIMIT} attempts at most"
    )
    run = Run(args.keep)
    lines: list[str] = []
    try:
        for group in GROUPS:
            lines.append(run.group(group))
    except (Stop, XippiosError, ValueError) as error:
        for line in lines:
            say(line)
        say(f"stopped after {run.sent} requests: {error}")
        return 1
    for line in lines:
        say(line)
    say(f"sent {run.sent} requests")
    return 0


if __name__ == "__main__":
    sys.exit(main())
