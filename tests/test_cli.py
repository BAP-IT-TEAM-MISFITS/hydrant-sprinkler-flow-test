"""The hsft command line, end to end on the synthetic mailbox. Nothing sends; local folders only."""

import csv
import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from hsft import config
from hsft.cli import app
from hsft.ledger import Ledger, State
from hsft.shadow import COLUMNS
from tests import _scan
from tests._fixtures import GOFORMZ_HYDRANT_NAME, blank_job_hydrant_pdf, build_mailbox

SHEET = "900101-12-example-road-sampleton-sprinkler-2026-12-01.pdf"
SPRINKLER_TEST = "900505-unit-4-7-sample-lane-exampleton-sprinkler-2026-12-03.pdf"
HYDRANT = "900101-12-example-road-sampleton-hydrant-2026-12-01.pdf"
INCOMPLETE = "900606-88-test-street-mockville-hydrant-2026-12-04.pdf"
ENV_NAMES = [value for name, value in vars(config).items() if name.startswith("HSFT_")]


class Hsft:
    def __init__(self, root: Path) -> None:
        self.inbox = build_mailbox(root / "inbox")
        self.store = root / "store"
        self.var = root / "var"
        self.out = root / "out"
        self.runner = CliRunner()

    def __call__(self, *args: str) -> Result:
        return self.runner.invoke(app, list(args))

    def ok(self, *args: str) -> str:
        result = self(*args)
        assert result.exit_code == 0, result.output
        return result.output

    def ledger(self) -> Ledger:
        return Ledger(self.var / "ledger.json")

    def state(self, filed_name: str) -> State:
        [entry] = [e for e in self.ledger().entries() if e.filed_name == filed_name]
        return entry.state


@pytest.fixture
def hsft(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Hsft]:
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    run = Hsft(tmp_path)
    monkeypatch.setenv(config.HSFT_INBOX_DIR, str(run.inbox))
    monkeypatch.setenv(config.HSFT_STORE_DIR, str(run.store))
    monkeypatch.setenv(config.HSFT_VAR_DIR, str(run.var))
    monkeypatch.setenv(config.HSFT_OUT_DIR, str(run.out))
    monkeypatch.setenv(config.HSFT_INTAKE_SENDERS, "forms@example.com")
    monkeypatch.setenv(config.HSFT_INTAKE_SUBJECTS, "flow test")
    monkeypatch.setenv(config.HSFT_DRAFT_TO, "Brett Example <brett@example.com>")
    yield run


def checked(hsft: Hsft, *names: str) -> None:
    hsft.ok("intake")
    for name in names:
        hsft.ok("check", name)


# --- Help and configuration ---------------------------------------------------------------------


def test_help_lists_every_command(hsft: Hsft) -> None:
    output = hsft.ok("--help")
    for command in ("intake", "status", "check", "decide", "draft", "prefill", "rules", "shadow"):
        assert command in output


def test_missing_setting_names_the_variable(hsft: Hsft, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(config.HSFT_VAR_DIR)
    result = hsft("status")
    assert result.exit_code == 1
    assert "HSFT_VAR_DIR" in result.output


def test_folders_inside_the_repository_are_refused(
    hsft: Hsft, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(config.HSFT_OUT_DIR, str(config.project_root() / "out"))
    result = hsft("status")
    assert result.exit_code == 1
    assert "outside the repository" in result.output


def test_gemini_flag_set_true_is_refused_until_m8(
    hsft: Hsft, monkeypatch: pytest.MonkeyPatch
) -> None:
    hsft.ok("intake")
    monkeypatch.setenv(config.HSFT_GEMINI_PHOTO_CHECK, "true")
    result = hsft("check", HYDRANT)
    assert result.exit_code == 1
    assert "HSFT_GEMINI_PHOTO_CHECK" in result.output
    assert hsft.state(HYDRANT) is State.FILED


# --- Intake and status --------------------------------------------------------------------------


def test_intake_files_and_reports_counts(hsft: Hsft) -> None:
    output = hsft.ok("intake")
    assert f"FILED          01-hydrant.eml / Annual Hydrant Flow Testing.pdf -> {HYDRANT}" in output
    assert "NEEDS_HUMAN" in output
    assert "Totals: FILED 6, ALREADY_FILED 1, NEEDS_HUMAN 5, SKIPPED 2, UNSUPPORTED 1" in output
    assert (hsft.store / HYDRANT).is_file()
    assert hsft.state(HYDRANT) is State.FILED


def test_intake_twice_files_nothing_new(hsft: Hsft) -> None:
    hsft.ok("intake")
    before = (hsft.var / "ledger.json").read_bytes()
    output = hsft.ok("intake")
    assert not any(line.startswith("FILED ") for line in output.splitlines())
    assert "ALREADY_FILED" in output
    assert (hsft.var / "ledger.json").read_bytes() == before


def test_status_lists_every_entry(hsft: Hsft) -> None:
    hsft.ok("intake")
    output = hsft.ok("status")
    assert HYDRANT in output
    assert output.count("RECEIVED") == 5
    assert output.count("FILED") >= 6


def test_status_on_an_empty_ledger(hsft: Hsft) -> None:
    assert "No forms in the ledger" in hsft.ok("status")


# --- Check and decide ---------------------------------------------------------------------------


def test_check_records_the_suggestion_and_shows_flags(hsft: Hsft) -> None:
    hsft.ok("intake")
    output = hsft.ok("check", INCOMPLETE)
    assert "Suggestion: SUGGEST_INCOMPLETE" in output
    assert "[BLOCKING] REQUIRED_BLANK" in output
    assert "hsft decide" in output
    entry = next(e for e in hsft.ledger().entries() if e.filed_name == INCOMPLETE)
    assert entry.state is State.CHECKED
    assert entry.suggestion == "SUGGEST_INCOMPLETE"


def test_check_again_shows_the_result_without_moving_state(hsft: Hsft) -> None:
    checked(hsft, HYDRANT)
    output = hsft.ok("check", HYDRANT)
    assert "Suggestion: SUGGEST_COMPLETE" in output
    assert hsft.state(HYDRANT) is State.CHECKED


def test_job_number_from_the_form_name_is_flagged_not_blocking(hsft: Hsft) -> None:
    (hsft.inbox / GOFORMZ_HYDRANT_NAME).write_bytes(blank_job_hydrant_pdf())
    assert "[ADVISORY] JOB_FROM_FORM_NAME" in hsft.ok("intake")
    output = hsft.ok("check", "900808-12-example-road-hydrant-2026-12-01.pdf")
    assert "JOB_FROM_FORM_NAME job_number: job number taken from form name" in output
    assert "REQUIRED_BLANK job_number" not in output


def test_check_by_sha_prefix(hsft: Hsft) -> None:
    hsft.ok("intake")
    entry = next(e for e in hsft.ledger().entries() if e.filed_name == HYDRANT)
    assert HYDRANT in hsft.ok("check", entry.sha256[:12])


@pytest.mark.parametrize(("ref", "message"), [("nope.pdf", "No form"), ("0", "No form")])
def test_unknown_reference_is_an_error(hsft: Hsft, ref: str, message: str) -> None:
    hsft.ok("intake")
    result = hsft("check", ref)
    assert result.exit_code == 1
    assert message in result.output


def test_unfiled_form_cannot_be_checked(hsft: Hsft) -> None:
    hsft.ok("intake")
    entry = next(e for e in hsft.ledger().entries() if e.state is State.RECEIVED)
    result = hsft("check", entry.sha256)
    assert result.exit_code == 1
    assert "not filed" in result.output


def test_changed_filed_copy_is_refused(hsft: Hsft) -> None:
    hsft.ok("intake")
    (hsft.store / HYDRANT).write_bytes(b"%PDF-1.4 changed")
    result = hsft("check", HYDRANT)
    assert result.exit_code == 1
    assert "changed since it was filed" in result.output


def test_decide_needs_a_check_first(hsft: Hsft) -> None:
    hsft.ok("intake")
    result = hsft("decide", HYDRANT, "--complete", "--reviewer", "Ian")
    assert result.exit_code == 1
    assert "not allowed" in result.output


def test_decide_needs_a_reviewer_and_a_choice(hsft: Hsft) -> None:
    checked(hsft, HYDRANT)
    assert hsft("decide", HYDRANT, "--complete").exit_code == 2
    assert hsft("decide", HYDRANT, "--reviewer", "Ian").exit_code == 2
    assert hsft.state(HYDRANT) is State.CHECKED


def test_decide_records_reviewer_and_sydney_time(hsft: Hsft) -> None:
    checked(hsft, HYDRANT)
    output = hsft.ok("decide", HYDRANT, "--complete", "--reviewer", "Ian")
    assert "DECIDED_COMPLETE" in output
    entry = next(e for e in hsft.ledger().entries() if e.filed_name == HYDRANT)
    assert entry.decision is not None
    assert entry.decision.reviewer == "Ian"
    assert str(entry.decision.at.tzinfo) == "Australia/Sydney"
    again = hsft("decide", HYDRANT, "--incomplete", "--reviewer", "Ian")
    assert again.exit_code == 1


# --- Draft --------------------------------------------------------------------------------------


def test_draft_for_an_incomplete_form(hsft: Hsft) -> None:
    checked(hsft, INCOMPLETE)
    output = hsft.ok("draft", INCOMPLETE, "--cea", "CEA Example <cea@example.com>")
    eml = hsft.out / "drafts" / INCOMPLETE.replace(".pdf", "-incomplete-draft.eml")
    assert str(eml) in output
    text = eml.read_text(encoding="utf-8")
    assert "X-Unsent: 1" in text
    assert "cea@example.com" in text
    assert "Nothing was sent" in output


def test_no_draft_when_the_check_suggests_complete(hsft: Hsft) -> None:
    checked(hsft, HYDRANT)
    output = hsft.ok("draft", HYDRANT)
    assert "No draft" in output
    assert not (hsft.out / "drafts").exists()


def test_draft_after_ian_decides_incomplete(hsft: Hsft) -> None:
    checked(hsft, HYDRANT)
    hsft.ok("decide", HYDRANT, "--incomplete", "--reviewer", "Ian")
    hsft.ok("draft", HYDRANT)
    assert (hsft.out / "drafts" / HYDRANT.replace(".pdf", "-incomplete-draft.md")).is_file()


def test_draft_needs_a_check_first(hsft: Hsft) -> None:
    hsft.ok("intake")
    result = hsft("draft", INCOMPLETE)
    assert result.exit_code == 1
    assert "hsft check" in result.output


def test_draft_refused_after_a_complete_decision(hsft: Hsft) -> None:
    checked(hsft, HYDRANT)
    hsft.ok("decide", HYDRANT, "--complete", "--reviewer", "Ian")
    result = hsft("draft", HYDRANT)
    assert result.exit_code == 1
    assert "complete" in result.output


# --- Pre-fill and verdict -----------------------------------------------------------------------


def test_prefill_refused_without_a_complete_decision(hsft: Hsft) -> None:
    checked(hsft, SHEET)
    result = hsft("prefill", SHEET)
    assert result.exit_code == 1
    assert "complete decision" in result.output
    assert not (hsft.out / "prefill").exists()


def test_prefill_writes_payload_marks_state_and_shows_verdict(hsft: Hsft) -> None:
    checked(hsft, SHEET)
    hsft.ok("decide", SHEET, "--complete", "--reviewer", "Ian")
    output = hsft.ok("prefill", SHEET)
    stem = SHEET.removesuffix(".pdf")
    payload = json.loads(
        (hsft.out / "prefill" / f"{stem}-prefill.json").read_text(encoding="utf-8")
    )
    assert payload["paste_at"] == "A16"
    assert (hsft.out / "prefill" / f"{stem}-prefill.csv").is_file()
    assert hsft.state(SHEET) is State.PREFILLED
    assert "Paste the CSV at A16" in output
    assert "Suggestion: " in output
    assert "Ian signs the verdict" in output
    hsft.ok("prefill", SHEET)
    assert hsft.state(SHEET) is State.PREFILLED


def test_hydrant_prefill_lists_flags(hsft: Hsft) -> None:
    checked(hsft, HYDRANT)
    hsft.ok("decide", HYDRANT, "--complete", "--reviewer", "Ian")
    output = hsft.ok("prefill", HYDRANT)
    assert "Paste the CSV at E11" in output
    assert "Flags: none" in output


# --- Rules --------------------------------------------------------------------------------------


def test_rules_print_shows_every_rule_and_status(hsft: Hsft) -> None:
    output = hsft.ok("rules", "print")
    assert "| hyd.required.job_number |" in output
    assert "PROPOSED_UNCONFIRMED" in output
    assert "min=not set" in output
    assert "mappings/prefill.toml" in output
    assert "mappings/curves.toml" in output


# --- Shadow scoring -----------------------------------------------------------------------------


def labels_csv(path: Path, *rows: list[str], header: tuple[str, ...] = COLUMNS) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    instructions = [["Sample Form Labels"], ["One row per form."], ["Pass, Fail or Incomplete."]]
    with path.open("w", encoding="utf-8", newline="") as handle:
        csv.writer(handle).writerows([*instructions, list(header), *rows])
    return path


def test_shadow_score_compares_labels_and_changes_nothing(
    hsft: Hsft, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checked(hsft, SHEET, INCOMPLETE)
    labels = labels_csv(
        tmp_path / "labels" / "labels.csv",
        ["1", "Sprinkler Flow Testing Sheet 900101", "Sprinkler", "Pass", "", "", ""],
        ["2", "Annual Hydrant Flow Testing 900606", "Hydrant", "Incomplete", "no photos", "", ""],
        ["3", "900101 hydrant", "Hydrant", "Pass", "", "", ""],
        ["4", "Sprinkler test 900505", "Sprinkler", "Fail", "", "", "10 forms"],
    )
    monkeypatch.setenv(config.HSFT_SHADOW_LABELS_CSV, str(labels))
    ledger_bytes = (hsft.var / "ledger.json").read_bytes()
    repo_files = set(_scan.iter_files(_scan.REPO_ROOT))

    output = hsft.ok("shadow", "score")

    assert (hsft.var / "ledger.json").read_bytes() == ledger_bytes
    assert set(_scan.iter_files(_scan.REPO_ROOT)) == repo_files
    with (hsft.out / "shadow" / "agreement.csv").open(encoding="utf-8", newline="") as handle:
        rows = {row["Filed name"]: row for row in csv.DictReader(handle)}
    assert set(rows) == {SHEET, INCOMPLETE, SPRINKLER_TEST}
    sheet = rows[SHEET]
    assert (sheet["Tool completeness"], sheet["Completeness agreement"]) == (
        "SUGGEST_COMPLETE",
        "AGREE",
    )
    # The synthetic sheet's readings stop short of its demand, so the tool suggests FAIL.
    assert (sheet["Tool verdict"], sheet["Verdict agreement"]) == ("FAIL", "DISAGREE")
    incomplete = rows[INCOMPLETE]
    assert (incomplete["Completeness agreement"], incomplete["Verdict agreement"]) == (
        "AGREE",
        "NOT_COMPARED",
    )
    unchecked = rows[SPRINKLER_TEST]
    assert unchecked["Tool completeness"] == "no suggestion (not checked)"
    assert unchecked["Completeness agreement"] == "NO_SUGGESTION"
    summary = (hsft.out / "shadow" / "agreement.md").read_text(encoding="utf-8")
    assert "matches 2 forms" in summary
    assert "900303-SITE-UNKNOWN-sprinkler-DATE-UNKNOWN.pdf" in summary
    assert "row 8 (# 4): Sprinkler test 900505: Fail" in summary
    assert "Labels scored: 3" in output
    assert "Nothing was recorded" in output


def test_shadow_labels_inside_the_repository_are_refused(
    hsft: Hsft, monkeypatch: pytest.MonkeyPatch
) -> None:
    hsft.ok("intake")
    monkeypatch.setenv(config.HSFT_SHADOW_LABELS_CSV, str(config.project_root() / "labels.csv"))
    result = hsft("shadow", "score")
    assert result.exit_code == 1
    assert "HSFT_SHADOW_LABELS_CSV must be outside the repository" in result.output
    assert not (hsft.out / "shadow").exists()


def test_shadow_score_needs_the_labels_setting(hsft: Hsft) -> None:
    result = hsft("shadow", "score")
    assert result.exit_code == 1
    assert "HSFT_SHADOW_LABELS_CSV" in result.output


def test_shadow_score_stops_on_a_renamed_column(
    hsft: Hsft, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    header = tuple("Verdict" if name == "Your verdict" else name for name in COLUMNS)
    labels = labels_csv(tmp_path / "labels" / "labels.csv", header=header)
    monkeypatch.setenv(config.HSFT_SHADOW_LABELS_CSV, str(labels))
    result = hsft("shadow", "score")
    assert result.exit_code == 1
    assert "'Your verdict'" in result.output
    assert not (hsft.out / "shadow").exists()
