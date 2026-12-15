"""Shadow-run scoring: Ian's labels (a local CSV export) against the tool's suggestions.

Synthetic labels only. Nothing here reads the network or a Google Sheet.
"""

import csv
from pathlib import Path

import pytest

from hsft.checks import CompletenessSuggestion
from hsft.forms import Classification
from hsft.shadow import (
    COLUMNS,
    Agreement,
    LabelsError,
    LabelSheet,
    ShadowScore,
    ToolForm,
    job_number_candidates,
    read_labels,
    score,
    write_shadow_report,
)
from hsft.verdict import Suggestion

FORM = "Form name (as shown in GoFormz)"
REASON = "Reason (one line, needed for Fail / Incomplete)"
HEADER = list(COLUMNS)
INSTRUCTIONS = [
    ["HSFT Pilot - Sample Form Labels (for Ian)"],
    ["One row per form. Type: Hydrant or Sprinkler."],
    ["Your verdict: Pass, Fail or Incomplete. A reason is needed for Fail and Incomplete."],
]
HYDRANT = Classification.HYDRANT
SPRINKLER = Classification.SPRINKLER
COMPLETE = CompletenessSuggestion.SUGGEST_COMPLETE
INCOMPLETE = CompletenessSuggestion.SUGGEST_INCOMPLETE


def label_row(
    form: str, kind: str, verdict: str, reason: str = "", notes: str = "", target: str = ""
) -> list[str]:
    return ["1", form, kind, verdict, reason, notes, target]


def write_csv(path: Path, rows: list[list[str]], *, bom: bool = False) -> Path:
    with path.open("w", encoding="utf-8-sig" if bom else "utf-8", newline="") as handle:
        csv.writer(handle).writerows(rows)
    return path


def labels(tmp_path: Path, *rows: list[str]) -> LabelSheet:
    return read_labels(write_csv(tmp_path / "labels.csv", [*INSTRUCTIONS, HEADER, *rows]))


def tool_form(
    job: str | None,
    kind: Classification,
    name: str,
    completeness: CompletenessSuggestion | None = COMPLETE,
    verdict: Suggestion | None = Suggestion.PASS,
) -> ToolForm:
    return ToolForm(
        sha256=name.encode().hex().ljust(64, "0")[:64],
        name=name,
        classification=kind,
        job_number=job,
        completeness=completeness,
        completeness_note="" if completeness else "not checked",
        verdict=verdict,
        verdict_note="" if verdict else "not filed",
    )


HYD = tool_form("909466", HYDRANT, "909466-site-hydrant-2026-12-01.pdf")
SPR = tool_form("909466", SPRINKLER, "909466-site-sprinkler-2026-12-01.pdf")


# --- Reading the labels CSV ---------------------------------------------------------------------


@pytest.mark.parametrize("header_row", [1, 4, 6])
def test_header_row_is_found_by_its_column_names(tmp_path: Path, header_row: int) -> None:
    above = [*INSTRUCTIONS, ["Notes"], [""]][: header_row - 1]
    rows = [*above, HEADER, label_row("909466 Hydrant", "Hydrant", "Pass")]
    sheet = read_labels(write_csv(tmp_path / "labels.csv", rows))
    assert sheet.header_row == header_row
    [label] = sheet.labels
    assert (label.form_name, label.kind_text, label.verdict_text) == (
        "909466 Hydrant",
        "Hydrant",
        "Pass",
    )
    assert label.row == header_row + 1


def test_bom_and_blank_lines_are_handled(tmp_path: Path) -> None:
    rows = [
        *INSTRUCTIONS,
        [],
        HEADER,
        [],
        label_row("909466 Hydrant", "Hydrant", "Pass"),
        ["", "", "", "", "", "", ""],
        ["7", "", "", "", "", "", "Target 10 forms"],
        label_row("909466 Sprinkler", "Sprinkler", "Fail", "pump curve below demand"),
    ]
    sheet = read_labels(write_csv(tmp_path / "labels.csv", rows, bom=True))
    assert sheet.header_row == 5
    assert [label.form_name for label in sheet.labels] == ["909466 Hydrant", "909466 Sprinkler"]
    # Blank lines are ignored; a numbered row with nothing labelled counts as an empty row.
    assert sheet.empty_rows == 1


def test_missing_column_is_named(tmp_path: Path) -> None:
    header = [name for name in HEADER if name != "Notes (optional)"]
    path = write_csv(tmp_path / "labels.csv", [*INSTRUCTIONS, header])
    with pytest.raises(LabelsError, match=r"missing.*Notes \(optional\)"):
        read_labels(path)


def test_renamed_column_names_missing_and_unexpected(tmp_path: Path) -> None:
    header = ["Verdict" if name == "Your verdict" else name for name in HEADER]
    path = write_csv(tmp_path / "labels.csv", [*INSTRUCTIONS, header])
    with pytest.raises(LabelsError) as error:
        read_labels(path)
    assert "'Your verdict'" in str(error.value)
    assert "'Verdict'" in str(error.value)


def test_no_header_row_is_an_error(tmp_path: Path) -> None:
    path = write_csv(tmp_path / "labels.csv", [*INSTRUCTIONS, ["a", "b", "c"]])
    with pytest.raises(LabelsError, match="no header row"):
        read_labels(path)


def test_target_column_is_ignored(tmp_path: Path) -> None:
    sheet = labels(tmp_path, label_row("909466 Hydrant", "Hydrant", "Pass", target="20 forms"))
    [label] = sheet.labels
    assert "20 forms" not in label.model_dump_json()


# --- Job number in the form name ----------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "909466 Annual Hydrant Flow Testing",
        "Annual Hydrant Flow Testing - 909466 - 12 Example St",
        "Sprinkler Flow Testing Sheet, 12 Example Rd Sampleton 2000 #909466",
    ],
)
def test_job_number_is_found_anywhere_in_the_form_name(name: str) -> None:
    assert job_number_candidates(name) == ("909466",)


def test_short_numbers_are_not_job_numbers() -> None:
    assert job_number_candidates("Hydrant test, 12 Example St Sampleton 2000") == ()


def test_two_job_numbers_are_two_candidates() -> None:
    assert job_number_candidates("909466 / 909467 Hydrant") == ("909466", "909467")


def test_label_without_a_job_number_is_unmatched(tmp_path: Path) -> None:
    result = score(labels(tmp_path, label_row("Hydrant at 12 Example St", "Hydrant", "Pass")), [])
    [unmatched] = result.unmatched
    assert "no job number" in unmatched.reason


def test_label_with_two_job_numbers_is_unmatched(tmp_path: Path) -> None:
    sheet = labels(tmp_path, label_row("909466 or 909467 Hydrant", "Hydrant", "Pass"))
    [unmatched] = score(sheet, [HYD]).unmatched
    assert "more than one job number" in unmatched.reason
    assert "909466, 909467" in unmatched.reason


# --- Matching -----------------------------------------------------------------------------------


def test_hydrant_and_sprinkler_rows_of_one_job_match_their_own_forms(tmp_path: Path) -> None:
    sheet = labels(
        tmp_path,
        label_row("Sprinkler Flow Testing Sheet 909466", "Sprinkler", "Pass"),
        label_row("Annual Hydrant Flow Testing 909466", "Hydrant", "Pass"),
    )
    result = score(sheet, [HYD, SPR])
    assert [(row.kind, row.form.name) for row in result.rows] == [
        (SPRINKLER, SPR.name),
        (HYDRANT, HYD.name),
    ]
    assert result.unmatched == ()
    assert result.not_on_list == ()


@pytest.mark.parametrize(
    ("kind_text", "verdict_text", "reason"),
    [
        ("Pump", "Pass", "unknown Type 'Pump'"),
        ("Hydrant", "Maybe", "unknown verdict 'Maybe'"),
        ("Hydrant", "", "verdict is blank"),
    ],
)
def test_unknown_type_or_verdict_is_unmatched(
    tmp_path: Path, kind_text: str, verdict_text: str, reason: str
) -> None:
    sheet = labels(tmp_path, label_row("909466 Hydrant", kind_text, verdict_text))
    [unmatched] = score(sheet, [HYD]).unmatched
    assert reason in unmatched.reason


def test_label_with_no_form_is_unmatched(tmp_path: Path) -> None:
    sheet = labels(tmp_path, label_row("449999 Hydrant", "Hydrant", "Pass"))
    [unmatched] = score(sheet, [HYD]).unmatched
    assert "no form in the ledger" in unmatched.reason


def test_label_matching_two_forms_is_unmatched_never_guessed(tmp_path: Path) -> None:
    second = tool_form("909466", HYDRANT, "909466-site-hydrant-2026-12-01-v2.pdf")
    sheet = labels(tmp_path, label_row("909466 Hydrant", "Hydrant", "Pass"))
    result = score(sheet, [HYD, second])
    [unmatched] = result.unmatched
    assert "matches 2 forms" in unmatched.reason
    assert result.rows == ()
    assert result.not_on_list == ()


def test_forms_not_on_the_list_include_job_unknown_and_unsure(tmp_path: Path) -> None:
    unknown = tool_form(None, HYDRANT, "JOB-UNKNOWN-site-hydrant-2026-12-01.pdf")
    unsure = tool_form(None, Classification.UNSURE, "notes.eml / notes.pdf", None, None)
    sheet = labels(tmp_path, label_row("909466 Hydrant", "Hydrant", "Pass"))
    result = score(sheet, [HYD, SPR, unknown, unsure])
    assert [form.name for form in result.not_on_list] == [SPR.name, unknown.name, unsure.name]


def test_duplicate_job_and_type_rows_are_listed_and_not_scored(tmp_path: Path) -> None:
    sheet = labels(
        tmp_path,
        label_row("909466 Hydrant", "Hydrant", "Pass"),
        label_row("Hydrant flow test 909466", "hydrant", "Fail", "low pressure"),
    )
    result = score(sheet, [HYD])
    assert [label.form_name for label in result.duplicates] == [
        "909466 Hydrant",
        "Hydrant flow test 909466",
    ]
    assert result.rows == ()
    assert result.not_on_list == ()


def test_fail_or_incomplete_without_reason_is_listed(tmp_path: Path) -> None:
    sheet = labels(
        tmp_path,
        label_row("909466 Hydrant", "Hydrant", "Fail"),
        label_row("909466 Sprinkler", "Sprinkler", "Incomplete", "  "),
        label_row("909467 Hydrant", "Hydrant", "Pass"),
        label_row("No number here", "Pump", "FAIL"),
    )
    result = score(sheet, [HYD, SPR])
    assert [label.form_name for label in result.missing_reason] == [
        "909466 Hydrant",
        "909466 Sprinkler",
        "No number here",
    ]


# --- Comparison ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tool", "expected"),
    [
        (INCOMPLETE, Agreement.AGREE),
        (COMPLETE, Agreement.DISAGREE),
        (None, Agreement.NO_SUGGESTION),
    ],
)
def test_incomplete_label_is_compared_with_completeness_only(
    tmp_path: Path, tool: CompletenessSuggestion | None, expected: Agreement
) -> None:
    form = tool_form("909466", HYDRANT, HYD.name, completeness=tool, verdict=Suggestion.FAIL)
    sheet = labels(tmp_path, label_row("909466 Hydrant", "Hydrant", "Incomplete", "no photos"))
    [row] = score(sheet, [form]).rows
    assert row.completeness is expected
    assert row.verdict_agreement is Agreement.NOT_COMPARED


@pytest.mark.parametrize(
    ("label", "tool", "expected"),
    [
        ("Pass", Suggestion.PASS, Agreement.AGREE),
        ("Pass", Suggestion.FAIL, Agreement.DISAGREE),
        ("Fail", Suggestion.FAIL, Agreement.AGREE),
        ("fail", Suggestion.PASS, Agreement.DISAGREE),
        ("Pass", None, Agreement.NO_SUGGESTION),
    ],
)
def test_pass_or_fail_label_is_compared_with_the_verdict(
    tmp_path: Path, label: str, tool: Suggestion | None, expected: Agreement
) -> None:
    form = tool_form("909466", HYDRANT, HYD.name, verdict=tool)
    sheet = labels(tmp_path, label_row("909466 Hydrant", "Hydrant", label, "reason"))
    [row] = score(sheet, [form]).rows
    assert row.verdict_agreement is expected
    assert row.completeness is Agreement.AGREE


def test_pass_label_records_completeness_separately(tmp_path: Path) -> None:
    form = tool_form("909466", HYDRANT, HYD.name, completeness=INCOMPLETE)
    sheet = labels(tmp_path, label_row("909466 Hydrant", "Hydrant", "Pass"))
    [row] = score(sheet, [form]).rows
    assert row.completeness is Agreement.DISAGREE
    assert row.verdict_agreement is Agreement.AGREE


# --- Report -------------------------------------------------------------------------------------


def full_score(tmp_path: Path) -> ShadowScore:
    unknown = tool_form(None, SPRINKLER, "JOB-UNKNOWN-site-sprinkler-2026-12-01.pdf")
    sheet = labels(
        tmp_path,
        label_row("909466 Hydrant", "Hydrant", "Pass", "", "checked twice", "20 forms"),
        label_row("909466 Sprinkler", "Sprinkler", "Incomplete"),
        label_row("No number here", "Hydrant", "Pass"),
    )
    return score(sheet, [HYD, SPR, unknown])


def test_report_lists_every_category_with_counts(tmp_path: Path) -> None:
    out = tmp_path / "out"
    csv_path, md_path = write_shadow_report(full_score(tmp_path), out)
    assert (csv_path, md_path) == (
        out / "shadow" / "agreement.csv",
        out / "shadow" / "agreement.md",
    )
    with csv_path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert [row["Filed name"] for row in rows] == [HYD.name, SPR.name]
    first = rows[0]
    assert first["Ian's label"] == "Pass"
    assert first["Tool completeness"] == "SUGGEST_COMPLETE"
    assert first["Completeness agreement"] == "AGREE"
    assert first["Tool verdict"] == "PASS"
    assert first["Verdict agreement"] == "AGREE"
    assert first["Ian's reason on disagreement"] == ""
    assert rows[1]["Verdict agreement"] == "NOT_COMPARED"
    assert "20 forms" not in csv_path.read_text(encoding="utf-8")
    summary = md_path.read_text(encoding="utf-8")
    for line in (
        "| Labels scored | 2 |",
        "| Unmatched labels | 1 |",
        "| Forms not on the list | 1 |",
        "| Duplicate job and Type rows | 0 |",
        "| Fail or Incomplete with no reason | 1 |",
        "| Completeness: agree | 1 |",
        "| Completeness: disagree | 1 |",
        "| Verdict: agree | 1 |",
        "| Verdict: not compared | 1 |",
    ):
        assert line in summary
    assert "no job number" in summary
    assert "JOB-UNKNOWN-site-sprinkler-2026-12-01.pdf" in summary
    assert "records nothing" in summary
