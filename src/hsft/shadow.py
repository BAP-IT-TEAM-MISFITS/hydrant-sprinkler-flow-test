"""Shadow-run scoring: compares the tool's suggestions with Ian's labels, from a local CSV only.

The labels are a CSV export of the tab "Labels (Ian)" of the Google Sheet "HSFT Pilot - Sample Form
Labels (for Ian)". The header row is found by its column names, never assumed, and a column is
never guessed by position. Scoring reads the ledger and the filed forms and records nothing.
"""

import csv
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from enum import StrEnum
from pathlib import Path
from typing import Final

from hsft.checks import CompletenessSuggestion
from hsft.forms import Classification
from hsft.models import Record
from hsft.verdict import Suggestion

COL_NUMBER: Final = "#"
COL_FORM: Final = "Form name (as shown in GoFormz)"
COL_TYPE: Final = "Type"
COL_VERDICT: Final = "Your verdict"
COL_REASON: Final = "Reason (one line, needed for Fail / Incomplete)"
COL_NOTES: Final = "Notes (optional)"
COL_TARGET: Final = "Target (suggestion)"  # read past, never used
COLUMNS: Final = (COL_NUMBER, COL_FORM, COL_TYPE, COL_VERDICT, COL_REASON, COL_NOTES, COL_TARGET)
# A row naming at least this many expected columns is the header row.
HEADER_MIN_MATCHES: Final = 3

# PROPOSED_UNCONFIRMED: a job number is a run of 5 or more digits, so street numbers and 4-digit
# postcodes are not taken for one (OPEN_ITEMS 36).
_JOB_CANDIDATE = re.compile(r"(?<!\d)\d{5,}(?!\d)")

KINDS: Final = {"hydrant": Classification.HYDRANT, "sprinkler": Classification.SPRINKLER}


class LabelsError(ValueError):
    """The labels CSV cannot be read as Ian's labels."""


class IanVerdict(StrEnum):
    PASS = "Pass"
    FAIL = "Fail"
    INCOMPLETE = "Incomplete"


class Agreement(StrEnum):
    AGREE = "AGREE"
    DISAGREE = "DISAGREE"
    NO_SUGGESTION = "NO_SUGGESTION"
    NOT_COMPARED = "NOT_COMPARED"


class Label(Record):
    """One labelled row of the sheet. `row` is its row number in the CSV, counted from 1."""

    row: int
    number: str
    form_name: str
    kind_text: str
    verdict_text: str
    reason: str
    notes: str


class LabelSheet(Record):
    header_row: int
    labels: tuple[Label, ...]
    empty_rows: int


class ToolForm(Record):
    """What the tool suggested for one ledger entry. A None suggestion carries a note saying why."""

    sha256: str
    name: str
    classification: Classification
    job_number: str | None
    completeness: CompletenessSuggestion | None
    completeness_note: str = ""
    verdict: Suggestion | None
    verdict_note: str = ""


class ScoredRow(Record):
    label: Label
    job_number: str
    kind: Classification
    verdict: IanVerdict
    form: ToolForm
    completeness: Agreement
    verdict_agreement: Agreement


class Unmatched(Record):
    label: Label
    reason: str


class ShadowScore(Record):
    header_row: int
    empty_rows: int
    rows: tuple[ScoredRow, ...]
    unmatched: tuple[Unmatched, ...]
    duplicates: tuple[Label, ...]
    not_on_list: tuple[ToolForm, ...]
    missing_reason: tuple[Label, ...]


# --- Reading the labels -------------------------------------------------------------------------


def _find_header(rows: Sequence[list[str]], path: Path) -> int:
    for index, row in enumerate(rows):
        if len({cell.strip() for cell in row} & set(COLUMNS)) >= HEADER_MIN_MATCHES:
            return index
    raise LabelsError(f"no header row found in {path}: expected the columns {list(COLUMNS)}")


def read_labels(path: Path) -> LabelSheet:
    """Read Ian's labels from a CSV export. A missing or renamed column stops with an error."""
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    start = _find_header(rows, path)
    header = [cell.strip() for cell in rows[start]]
    missing = [name for name in COLUMNS if name not in header]
    unexpected = [cell for cell in header if cell and cell not in COLUMNS]
    if missing:
        raise LabelsError(
            f"labels header on row {start + 1} is missing {missing}; "
            f"unexpected columns {unexpected}"
        )
    repeated = sorted(name for name, count in Counter(header).items() if name and count > 1)
    if repeated:
        raise LabelsError(f"labels header on row {start + 1} repeats {repeated}")
    position = {name: header.index(name) for name in COLUMNS}
    labels: list[Label] = []
    empty = 0
    for index, row in enumerate(rows[start + 1 :], start=start + 2):
        if not any(cell.strip() for cell in row):
            continue

        def cell(name: str, row: list[str] = row) -> str:
            at = position[name]
            return row[at].strip() if at < len(row) else ""

        values = [cell(name) for name in (COL_FORM, COL_TYPE, COL_VERDICT, COL_REASON, COL_NOTES)]
        if not any(values):
            empty += 1
            continue
        form_name, kind_text, verdict_text, reason, notes = values
        labels.append(
            Label(
                row=index,
                number=cell(COL_NUMBER),
                form_name=form_name,
                kind_text=kind_text,
                verdict_text=verdict_text,
                reason=reason,
                notes=notes,
            )
        )
    return LabelSheet(header_row=start + 1, labels=tuple(labels), empty_rows=empty)


def job_number_candidates(text: str) -> tuple[str, ...]:
    """Distinct job number candidates in a form name, in order of appearance."""
    return tuple(dict.fromkeys(_JOB_CANDIDATE.findall(text)))


# --- Scoring ------------------------------------------------------------------------------------


class _Parsed(Record):
    label: Label
    job_number: str
    kind: Classification
    verdict: IanVerdict


def _parse(label: Label) -> _Parsed | str:
    problems: list[str] = []
    jobs = job_number_candidates(label.form_name)
    if not jobs:
        problems.append("no job number found in the form name")
    elif len(jobs) > 1:
        problems.append(f"more than one job number in the form name: {', '.join(jobs)}")
    kind = KINDS.get(label.kind_text.lower())
    if kind is None:
        problems.append(f"unknown Type {label.kind_text!r}")
    verdicts = {verdict.value.lower(): verdict for verdict in IanVerdict}
    verdict = verdicts.get(label.verdict_text.lower())
    if not label.verdict_text:
        problems.append("verdict is blank")
    elif verdict is None:
        problems.append(f"unknown verdict {label.verdict_text!r}")
    if problems or kind is None or verdict is None:
        return "; ".join(problems)
    return _Parsed(label=label, job_number=jobs[0], kind=kind, verdict=verdict)


def _completeness(verdict: IanVerdict, tool: CompletenessSuggestion | None) -> Agreement:
    if tool is None:
        return Agreement.NO_SUGGESTION
    expected = (
        CompletenessSuggestion.SUGGEST_INCOMPLETE
        if verdict is IanVerdict.INCOMPLETE
        else CompletenessSuggestion.SUGGEST_COMPLETE
    )
    return Agreement.AGREE if tool is expected else Agreement.DISAGREE


def _verdict(verdict: IanVerdict, tool: Suggestion | None) -> Agreement:
    if verdict is IanVerdict.INCOMPLETE:
        return Agreement.NOT_COMPARED
    if tool is None:
        return Agreement.NO_SUGGESTION
    expected = Suggestion.PASS if verdict is IanVerdict.PASS else Suggestion.FAIL
    return Agreement.AGREE if tool is expected else Agreement.DISAGREE


def score(sheet: LabelSheet, forms: Iterable[ToolForm]) -> ShadowScore:
    """Match each label to one form by job number and Type, and compare. Never guesses a match."""
    forms = tuple(forms)
    unmatched: list[Unmatched] = []
    parsed: list[_Parsed] = []
    for label in sheet.labels:
        result = _parse(label)
        if isinstance(result, str):
            unmatched.append(Unmatched(label=label, reason=result))
        else:
            parsed.append(result)
    needs_reason = {IanVerdict.FAIL.value.lower(), IanVerdict.INCOMPLETE.value.lower()}
    missing_reason = tuple(
        label
        for label in sheet.labels
        if label.verdict_text.lower() in needs_reason and not label.reason
    )
    keys = Counter((item.job_number, item.kind) for item in parsed)
    duplicates = tuple(item.label for item in parsed if keys[(item.job_number, item.kind)] > 1)
    rows: list[ScoredRow] = []
    for item in parsed:
        if keys[(item.job_number, item.kind)] > 1:
            continue
        matches = [
            form
            for form in forms
            if form.job_number == item.job_number and form.classification is item.kind
        ]
        if not matches:
            reason = f"no form in the ledger for job {item.job_number} {item.kind.lower()}"
            unmatched.append(Unmatched(label=item.label, reason=reason))
            continue
        if len(matches) > 1:
            names = ", ".join(form.name for form in matches)
            reason = f"matches {len(matches)} forms ({names}); not guessed"
            unmatched.append(Unmatched(label=item.label, reason=reason))
            continue
        [form] = matches
        rows.append(
            ScoredRow(
                label=item.label,
                job_number=item.job_number,
                kind=item.kind,
                verdict=item.verdict,
                form=form,
                completeness=_completeness(item.verdict, form.completeness),
                verdict_agreement=_verdict(item.verdict, form.verdict),
            )
        )
    on_list = set(keys)
    not_on_list = tuple(
        form for form in forms if (form.job_number, form.classification) not in on_list
    )
    unmatched.sort(key=lambda item: item.label.row)
    return ShadowScore(
        header_row=sheet.header_row,
        empty_rows=sheet.empty_rows,
        rows=tuple(rows),
        unmatched=tuple(unmatched),
        duplicates=duplicates,
        not_on_list=not_on_list,
        missing_reason=missing_reason,
    )


# --- Report -------------------------------------------------------------------------------------

REPORT_COLUMNS: Final = (
    "#",
    "Job number",
    "Type",
    "Filed name",
    "Ian's label",
    "Ian's reason",
    "Tool completeness",
    "Completeness agreement",
    "Tool verdict",
    "Verdict agreement",
    "Ian's reason on disagreement",
)


def _suggested(value: str | None, note: str) -> str:
    if value is None:
        return f"no suggestion ({note})" if note else "no suggestion"
    return f"{value} ({note})" if note else value


def _report_row(row: ScoredRow) -> list[str]:
    form = row.form
    return [
        row.label.number,
        row.job_number,
        row.label.kind_text,
        form.name,
        row.verdict.value,
        row.label.reason,
        _suggested(form.completeness, form.completeness_note),
        row.completeness.value,
        _suggested(form.verdict, form.verdict_note),
        row.verdict_agreement.value,
        "",
    ]


def counts(result: ShadowScore) -> list[tuple[str, int]]:
    """Count of each category, for the summary. Never a target."""
    completeness = Counter(row.completeness for row in result.rows)
    verdicts = Counter(row.verdict_agreement for row in result.rows)
    counts = [
        ("Labels scored", len(result.rows)),
        ("Unmatched labels", len(result.unmatched)),
        ("Forms not on the list", len(result.not_on_list)),
        ("Duplicate job and Type rows", len(result.duplicates)),
        ("Fail or Incomplete with no reason", len(result.missing_reason)),
        ("Empty rows skipped", result.empty_rows),
    ]
    names = {
        Agreement.AGREE: "agree",
        Agreement.DISAGREE: "disagree",
        Agreement.NO_SUGGESTION: "no suggestion",
        Agreement.NOT_COMPARED: "not compared",
    }
    counts += [(f"Completeness: {names[value]}", completeness[value]) for value in Agreement]
    counts += [(f"Verdict: {names[value]}", verdicts[value]) for value in Agreement]
    return counts


def _label_line(label: Label) -> str:
    return f"row {label.row} (# {label.number or '-'}): {label.form_name or '(blank)'}"


def _summary(result: ShadowScore) -> str:
    lines = [
        "# HSFT shadow run: agreement with Ian's labels",
        "",
        "Shadow scoring records nothing: the ledger is not changed and no decision is made.",
        f"Labels header found on row {result.header_row}. Per-form detail: agreement.csv.",
        "",
        "| Category | Count |",
        "|---|---|",
        *(f"| {name} | {count} |" for name, count in counts(result)),
        "",
        "## Unmatched labels",
        "",
        *(f"- {_label_line(item.label)}: {item.reason}" for item in result.unmatched),
        "",
        "## Forms not on the list",
        "",
        *(
            f"- {form.name} ({form.classification}, job {form.job_number or 'JOB-UNKNOWN'})"
            for form in result.not_on_list
        ),
        "",
        "## Duplicate job and Type rows (not scored)",
        "",
        *(f"- {_label_line(label)}" for label in result.duplicates),
        "",
        "## Fail or Incomplete with no reason",
        "",
        *(f"- {_label_line(label)}: {label.verdict_text}" for label in result.missing_reason),
    ]
    return "\n".join(lines) + "\n"


def write_shadow_report(result: ShadowScore, out_dir: Path) -> tuple[Path, Path]:
    """Write shadow/agreement.csv and shadow/agreement.md under out_dir (outside the repository)."""
    folder = out_dir / "shadow"
    folder.mkdir(parents=True, exist_ok=True)
    csv_path = folder / "agreement.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(REPORT_COLUMNS)
        writer.writerows(_report_row(row) for row in result.rows)
    md_path = folder / "agreement.md"
    md_path.write_text(_summary(result), encoding="utf-8", newline="\n")
    return csv_path, md_path
