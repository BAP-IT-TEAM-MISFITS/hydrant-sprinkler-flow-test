"""F. Step 22 intake and filing on the synthetic mailbox."""

import hashlib
from datetime import UTC, datetime
from pathlib import Path

import pytest

from hsft.config import IntakePatterns
from hsft.filing import DATE_MISSING, SITE_MISSING, LocalFileStore
from hsft.forms import JOB_FROM_FORM_NAME, Classification
from hsft.intake import FILED_AS_VERSION, Action, IntakeReport, run_intake
from hsft.ledger import Ledger, State
from hsft.messages import DirectoryMessageSource
from hsft.models import Template
from tests._fixtures import (
    GOFORMZ_HYDRANT_NAME,
    blank_job_hydrant_pdf,
    build_mailbox,
    pdf_from_rows,
)

AT = datetime(2026, 12, 1, 22, 0, tzinfo=UTC)
PATTERNS = IntakePatterns(senders=("forms@example.com",), subjects=("flow test",))

HYDRANT_900101 = "900101-12-example-road-sampleton-hydrant-2026-12-01.pdf"
EXPECTED = [
    ("01-hydrant.eml", Classification.HYDRANT, Action.FILED, HYDRANT_900101),
    (
        "02-sprinkler-sheet.eml",
        Classification.SPRINKLER,
        Action.FILED,
        "900101-12-example-road-sampleton-sprinkler-2026-12-01.pdf",
    ),
    ("03-quote.eml", Classification.NOT_A_FLOW_FORM, Action.SKIPPED, None),
    ("04-duplicate.eml", Classification.HYDRANT, Action.ALREADY_FILED, HYDRANT_900101),
    ("05-unsure.eml", Classification.UNSURE, Action.NEEDS_HUMAN, None),
    ("06-no-attachment.eml", Classification.UNSURE, Action.NEEDS_HUMAN, None),
    ("07-chit-chat.eml", Classification.NOT_A_FLOW_FORM, Action.SKIPPED, None),
    (
        "08-sheet-blank-site.eml",
        Classification.SPRINKLER,
        Action.FILED,
        "900303-SITE-UNKNOWN-sprinkler-DATE-UNKNOWN.pdf",
    ),
    ("09-shared-form.eml", Classification.UNSURE, Action.NEEDS_HUMAN, None),
    ("10-unreadable.eml", Classification.UNSURE, Action.NEEDS_HUMAN, None),
    ("10-unreadable.eml", Classification.UNSURE, Action.NEEDS_HUMAN, None),
    (
        "11-hydrant-corrected.eml",
        Classification.HYDRANT,
        Action.FILED,
        "900101-12-example-road-sampleton-hydrant-2026-12-01-v2.pdf",
    ),
    (
        "12-forwarded.eml",
        Classification.HYDRANT,
        Action.FILED,
        "900606-88-test-street-mockville-hydrant-2026-12-04.pdf",
    ),
    (
        "loose-sprinkler-test.pdf",
        Classification.SPRINKLER,
        Action.FILED,
        "900505-unit-4-7-sample-lane-exampleton-sprinkler-2026-12-03.pdf",
    ),
    ("notes.txt", None, Action.UNSUPPORTED, None),
]
FILED_NAMES = {name for _, _, action, name in EXPECTED if action is Action.FILED}


def digests(folder: Path) -> dict[str, str]:
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(folder.iterdir())
    }


class Run:
    def __init__(self, tmp_path: Path) -> None:
        self.inbox = build_mailbox(tmp_path / "inbox")
        self.store_dir = tmp_path / "store"
        self.ledger_path = tmp_path / "var" / "ledger.json"

    def intake(self) -> tuple[IntakeReport, Ledger]:
        ledger = Ledger(self.ledger_path)
        report = run_intake(
            DirectoryMessageSource(self.inbox),
            LocalFileStore(self.store_dir),
            ledger,
            PATTERNS,
            at=AT,
        )
        return report, ledger


@pytest.fixture
def run(tmp_path: Path) -> Run:
    return Run(tmp_path)


def test_first_run_classifies_files_and_skips(run: Run) -> None:
    report, _ = run.intake()
    actual = [
        (item.source, item.classification, item.action, item.filed_name) for item in report.items
    ]
    assert actual == EXPECTED


def test_goformz_sheet_title_without_redmen_is_filed(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    rows = [["TESTING SHEET"], ["Job #", "900707"], ["Date", "05-12-2026"]]
    (inbox / "goformz-sheet.pdf").write_bytes(pdf_from_rows("SPRINKLER FLOW", rows))
    report = run_intake(
        DirectoryMessageSource(inbox),
        LocalFileStore(tmp_path / "store"),
        Ledger(tmp_path / "var" / "ledger.json"),
        PATTERNS,
        at=AT,
    )
    [item] = report.items
    assert (item.classification, item.template, item.action) == (
        Classification.SPRINKLER,
        Template.SPRINKLER_SHEET,
        Action.FILED,
    )
    assert item.filed_name == "900707-SITE-UNKNOWN-sprinkler-2026-12-05.pdf"


def test_blank_hydrant_job_number_is_filed_from_the_form_name(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / GOFORMZ_HYDRANT_NAME).write_bytes(blank_job_hydrant_pdf())
    ledger = Ledger(tmp_path / "var" / "ledger.json")
    report = run_intake(
        DirectoryMessageSource(inbox), LocalFileStore(tmp_path / "store"), ledger, PATTERNS, at=AT
    )
    [item] = report.items
    assert item.filed_name == "900808-12-example-road-hydrant-2026-12-01.pdf"
    assert [flag.code for flag in item.flags if flag.field == "job_number"] == [JOB_FROM_FORM_NAME]
    [entry] = ledger.entries()
    assert entry.job_number == "900808"


def test_store_holds_exactly_the_flow_forms_unchanged(run: Run) -> None:
    report, _ = run.intake()
    assert set(digests(run.store_dir)) == FILED_NAMES
    for item in report.items:
        if item.action is Action.FILED:
            assert item.filed_name is not None
            stored = (run.store_dir / item.filed_name).read_bytes()
            assert hashlib.sha256(stored).hexdigest() == item.sha256


def test_originals_are_never_modified_or_deleted(run: Run) -> None:
    before = digests(run.inbox)
    run.intake()
    run.intake()
    assert digests(run.inbox) == before


def test_second_run_changes_nothing(run: Run) -> None:
    first, ledger = run.intake()
    ledger.save()
    store_before = digests(run.store_dir)
    ledger_before = run.ledger_path.read_bytes()

    second, ledger = run.intake()
    assert not ledger.changed
    ledger.save()
    assert digests(run.store_dir) == store_before
    assert run.ledger_path.read_bytes() == ledger_before
    assert not [item for item in second.items if item.action is Action.FILED]
    for one, two in zip(first.items, second.items, strict=True):
        if one.action is Action.FILED:
            assert two.action is Action.ALREADY_FILED
            assert two.filed_name == one.filed_name
            assert two.reason == f"already filed as {one.filed_name}"


def test_ledger_tracks_filed_and_unsure_items(run: Run) -> None:
    report, ledger = run.intake()
    for item in report.items:
        entry = ledger.get(item.sha256) if item.sha256 else None
        if item.action is Action.FILED:
            assert entry is not None
            assert entry.state is State.FILED
            assert entry.filed_name == item.filed_name
        elif item.action is Action.NEEDS_HUMAN:
            assert entry is not None
            assert entry.state is State.RECEIVED
        elif item.action is Action.SKIPPED:
            assert entry is None


def test_dual_site_forms_are_kept_apart(run: Run) -> None:
    _, ledger = run.intake()
    keys = {
        (entry.job_number, entry.template.kind)
        for entry in ledger.entries()
        if entry.template is not None and entry.job_number == "900101"
    }
    assert {kind.value for _, kind in keys} == {"hydrant", "sprinkler"}


def reason(report: IntakeReport, source: str, index: int = 0) -> str:
    return [item.reason for item in report.items if item.source == source][index]


def test_reasons_say_why(run: Run) -> None:
    report, _ = run.intake()
    assert "no known form title" in reason(report, "05-unsure.eml")
    assert "no PDF attachment" in reason(report, "06-no-attachment.eml")
    assert "more than one form title" in reason(report, "09-shared-form.eml")
    assert "no text layer" in reason(report, "10-unreadable.eml", 0)
    assert "could not be read" in reason(report, "10-unreadable.eml", 1)


def test_filing_flags_are_reported(run: Run) -> None:
    report, _ = run.intake()
    flags = {item.source: {flag.code for flag in item.flags} for item in report.items}
    assert flags["08-sheet-blank-site.eml"] == {SITE_MISSING, DATE_MISSING}
    assert flags["11-hydrant-corrected.eml"] == {FILED_AS_VERSION}
    assert flags["01-hydrant.eml"] == set()


def test_without_patterns_a_flow_email_without_pdf_is_skipped(run: Run) -> None:
    ledger = Ledger(run.ledger_path)
    report = run_intake(
        DirectoryMessageSource(run.inbox),
        LocalFileStore(run.store_dir),
        ledger,
        IntakePatterns(senders=(), subjects=()),
        at=AT,
    )
    [item] = [item for item in report.items if item.source == "06-no-attachment.eml"]
    assert item.action is Action.SKIPPED


def test_summary_counts(run: Run) -> None:
    report, _ = run.intake()
    assert report.counts() == {
        Action.FILED: 6,
        Action.ALREADY_FILED: 1,
        Action.NEEDS_HUMAN: 5,
        Action.SKIPPED: 2,
        Action.UNSUPPORTED: 1,
    }
