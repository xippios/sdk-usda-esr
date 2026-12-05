"""``docs/upstream/OBSERVED.md`` as committed: what ESR does that no page of the snapshot states.

sdk-core's conventions §3 keep these notes in one file written by hand, which the capture
script neither writes nor checks and ``FETCHED.md`` lists in a row of its own, and give
each note its evidence: the probe that showed it, its date, its operation and its sample, a
recording under ``tests/fixtures/``, or its request where the probe kept no answer. A note
here is a ``###`` section, and its last paragraph, ``Probe:``, names them. The notes on what
FAS states of its data hold what no page read states, and their last paragraph,
``Observed:``, names the pages read in place of an operation; the file's opening says so
(https://github.com/xippios/sdk-usda-esr/issues/110). ``CLAUDE.md`` and ``params.py`` keep
the package's rules and point here.

Core's family check holds three rules of the file from core 0.4.1 on (sdk-core ADR-0044):
the row of ``FETCHED.md``, the label and date that open each note's last paragraph, and the
files its code spans cite, and the whole of ``FETCHED.md`` from the first run of the ported
snapshot script that fetches. The tests here hold what it does not read: each probe's
operation, recording or request, and the dates of its recordings.
"""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "xippios" / "usda" / "esr"
UPSTREAM = ROOT / "docs" / "upstream"
OBSERVED = UPSTREAM / "OBSERVED.md"
DATE = re.compile(r"\b20\d\d-\d\d-\d\d\b")
CITED = re.compile(r"`((?:tests|docs|src)/[^`\s]+\.[a-z]+)`")
REQUEST = re.compile(r"`GET (/api/esr/[^`\s]+)`")
OPERATION = re.compile(r"`(ESRData_\w+)`")
NOT_KEPT = "kept no answer"
PROBE = re.compile(r"\bprobed\b|\bnot kept\b")
"""How a text tells a probe: probed, or its answer not kept. A size that a task's docstring
gives agents, such as ``tasks.py``'s counts "as measured", tells no probe."""
REFERENCE = re.compile(r"^\[[^\]\n]+\]: \S+\n?", re.MULTILINE)
"""A link reference definition, which renders as nothing and is no note's paragraph."""
SNAPSHOT_PAGE = re.compile(r"`docs/upstream/(pages/[^`\s]+)`")
"""A page of the snapshot that a note cites, by its file under ``docs/upstream/``."""
PAGE = re.compile(rf"{SNAPSHOT_PAGE.pattern}|https://\S+")
"""A page a note was observed on: a file of the snapshot, or a URL."""


def text() -> str:
    return OBSERVED.read_text(encoding="utf-8")


def notes() -> dict[str, list[str]]:
    """Each note's heading and its paragraphs, each paragraph's lines joined by a space.

    A ``##`` heading groups notes and is none itself.
    """
    parts = re.split(r"^(##|###) (.+)$", REFERENCE.sub("", text()), flags=re.MULTILINE)
    return {
        heading: [" ".join(block.split()) for block in body.split("\n\n") if block.strip()]
        for level, heading, body in zip(parts[1::3], parts[2::3], parts[3::3], strict=True)
        if level == "###"
    }


def operations() -> dict[str, re.Pattern[str]]:
    """The snapshot's operations: each ``operationId`` and its path as a pattern."""
    document = json.loads((UPSTREAM / "openapi" / "portal-document.json").read_text("utf-8"))
    found: dict[str, re.Pattern[str]] = {}
    for path, methods in document["paths"].items():
        parts = ["[^/]+" if part.startswith("{") else re.escape(part) for part in path.split("/")]
        for operation in methods.values():
            found[operation["operationId"]] = re.compile("/".join(parts))
    return found


def test_every_note_ends_with_its_probe() -> None:
    """A probe of the API names an operation of the snapshot, and a recording or a request; a
    note observed on pages, its last paragraph opening ``Observed:``, names the pages, a file
    of the snapshot or a URL. The family check holds the label and the date."""
    known = operations()
    found = notes()
    assert found
    for heading, paragraphs in found.items():
        probe = paragraphs[-1]
        if probe.startswith("Observed:"):
            assert PAGE.search(probe), heading
            continue
        named = OPERATION.findall(probe)
        assert named, heading
        assert set(named) <= set(known), heading
        assert CITED.search(probe) or REQUEST.search(probe), heading


def test_every_probe_a_note_names_has_its_own_date() -> None:
    """A recording's day, from its ``recorded_at``, is a date of its ``Probe:`` paragraph,
    and a request that kept no answer has a date in its own sentence."""
    for heading, paragraphs in notes().items():
        probe = paragraphs[-1]
        for path in CITED.findall(probe):
            if path.startswith("tests/fixtures/"):
                recorded = json.loads((ROOT / path).read_text("utf-8"))["recorded_at"]
                assert recorded[:10] in DATE.findall(probe), f"{heading}: {path}"
        for sentence in re.split(r"(?<=\.) (?=[A-Z])", probe):
            if REQUEST.search(sentence):
                assert DATE.search(sentence), f"{heading}: {sentence}"


FAS_STATES = "What FAS states of its data"
"""The ``##`` section whose notes are observed on pages, each ending ``Observed:``."""


def lead(heading: str) -> str:
    """The text of a ``##`` section before its first note, its lines joined by a space."""
    section = text().split(f"\n## {heading}\n", 1)[1]
    return " ".join(section.split("\n### ", 1)[0].split())


def test_the_opening_names_both_kinds_of_evidence() -> None:
    """The opening, the text before the first ``##`` heading, says what the notes hold and how
    each names its evidence: a probe of the API by its operation under ``Probe:``, and the
    notes on what FAS states of its data, what no page read states, by the pages read under
    ``Observed:``, a page of the snapshot by its file and any other by its URL. The section's
    own lead says the same of its notes (conventions §3, sdk-core ADR-0028, decision 5;
    https://github.com/xippios/sdk-usda-esr/issues/110)."""
    opening = " ".join(text().split("\n## ", 1)[0].split())
    assert "`Probe:`" in opening
    assert "`Observed:`" in opening
    assert f'"{FAS_STATES}"' in opening
    assert "no page read states" in opening
    section = lead(FAS_STATES)
    assert "no page read states" in section
    assert "`Observed:`" in section
    found = notes()
    under = text().split(f"\n## {FAS_STATES}\n", 1)[1].split("\n## ", 1)[0]
    headings = re.findall(r"^### (.+)$", under, flags=re.MULTILINE)
    assert len(headings) == 3
    assert all(found[heading][-1].startswith("Observed:") for heading in headings)


def test_a_page_a_note_cites_from_the_snapshot_is_a_file_of_fetched_md() -> None:
    """What FAS states of its data, the quantities, the weekly release and its zone, is noted
    from the pages that state it, and a page the snapshot keeps is cited by its file, which
    ``FETCHED.md`` lists in a row of its own."""
    fetched = (UPSTREAM / "FETCHED.md").read_text(encoding="utf-8")
    files = {line.split("|")[1].strip() for line in fetched.splitlines() if line.startswith("| ")}
    cited = {
        page
        for paragraphs in notes().values()
        if paragraphs[-1].startswith("Observed:")
        for page in SNAPSHOT_PAGE.findall(paragraphs[-1])
    }
    assert cited == {"pages/cfr-7-part-20.xml"}
    assert cited <= files


def test_a_probe_that_kept_no_answer_names_its_request() -> None:
    """Where no recording holds the answer, the request stands in its place."""
    for heading, paragraphs in notes().items():
        if NOT_KEPT in paragraphs[-1]:
            assert REQUEST.search(paragraphs[-1]), heading


def test_every_request_is_one_of_the_snapshots_operations() -> None:
    paths = REQUEST.findall(text())
    assert paths
    patterns = operations().values()
    assert [path for path in paths if not any(p.fullmatch(path) for p in patterns)] == []


def test_the_rules_point_to_the_notes() -> None:
    """``CLAUDE.md`` and ``params.py`` say what the package does with what ESR does."""
    for path in (ROOT / "CLAUDE.md", PACKAGE / "params.py"):
        rules = " ".join(path.read_text(encoding="utf-8").split())
        assert "docs/upstream/OBSERVED.md" in rules, path.name


def test_no_probe_stands_outside_the_notes() -> None:
    """The probes themselves, kept or not, stand in ``OBSERVED.md`` alone: neither
    ``CLAUDE.md`` nor any module of the package tells one."""
    found = [
        f"{path.relative_to(ROOT)}: {match.group(0)}"
        for path in [ROOT / "CLAUDE.md", *sorted(PACKAGE.rglob("*.py"))]
        for match in PROBE.finditer(" ".join(path.read_text(encoding="utf-8").split()))
    ]
    assert found == []
