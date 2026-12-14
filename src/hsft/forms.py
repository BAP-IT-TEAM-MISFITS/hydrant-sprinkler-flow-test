"""Form templates: printed titles, field labels, and reading header values next to their labels.

Labels are the printed field labels recorded in the HSFT vault field lists. A value is the text to
the right of its label on the same printed line, up to the next known label. A label that cannot
be found is a flag, never a guessed value.
"""

import re
from enum import StrEnum
from typing import Final

from hsft.models import Flag, Record, Severity, Template
from hsft.pdf_text import PdfText, Word

LABEL_NOT_FOUND = "LABEL_NOT_FOUND"


class Classification(StrEnum):
    """Step 22 result for one PDF or message."""

    HYDRANT = "HYDRANT"
    SPRINKLER = "SPRINKLER"
    NOT_A_FLOW_FORM = "NOT_A_FLOW_FORM"
    UNSURE = "UNSURE"


TITLES: Final[dict[Template, tuple[re.Pattern[str], ...]]] = {
    Template.HYDRANT_REPORT: (
        re.compile(r"\bredmen\s+hydrant\s+flow\s+testing\s+report\b", re.IGNORECASE),
        re.compile(r"\bannual\s+hydrant\s+flow\s+testing\b", re.IGNORECASE),
    ),
    Template.SPRINKLER_SHEET: (
        re.compile(r"\bredmen\s+sprinkler\s+flow\s+testing\s+sheet\b", re.IGNORECASE),
    ),
    Template.SPRINKLER_TEST: (
        re.compile(r"\bredmen\s+sprinkler\s+flow\s+test\b", re.IGNORECASE),
        re.compile(r"\bannual\s+sprinkler\s+flow\s+test\b", re.IGNORECASE),
    ),
}
_FLOW_TEST_WORDS = re.compile(r"hydrant|sprinkler|flow\s*test", re.IGNORECASE)


def _report_labels(subject: str) -> tuple[str, ...]:
    return (
        "Date",
        "Time",
        "Job number",
        "Site / address",
        "Name of tester",
        f"System duty requirements (as per {subject} block plan)",
        f"Number of {subject}s located on site",
        f"Elevation of highest {subject} from booster",
        f"Location of most hydraulically disadvantaged {subject}",
        "Towns mains pressure at booster",
        "Flow orifice size",
        "Flow oriface size",
        f"Pressure at {subject} (static)",
        f"Pressure at {subject} (flowing)",
        "Result",
        "Site photos",
        "Test photos",
    )


LABELS: Final[dict[Template, tuple[str, ...]]] = {
    Template.HYDRANT_REPORT: _report_labels("hydrant"),
    Template.SPRINKLER_TEST: _report_labels("sprinkler"),
    Template.SPRINKLER_SHEET: (
        "Site",
        "Date",
        "Job #",
        "Annubar size",
        "Probe",
        "Pumps",
        "Duty requirements (L/M @ KPA)",
    ),
}

HEADER_LABELS: Final[dict[Template, dict[str, str]]] = {
    Template.HYDRANT_REPORT: {
        "job_number": "Job number",
        "site": "Site / address",
        "test_date": "Date",
    },
    Template.SPRINKLER_TEST: {
        "job_number": "Job number",
        "site": "Site / address",
        "test_date": "Date",
    },
    Template.SPRINKLER_SHEET: {"job_number": "Job #", "site": "Site", "test_date": "Date"},
}


def templates_in(text: str) -> set[Template]:
    """Every template whose printed title appears in the text."""
    return {
        template
        for template, patterns in TITLES.items()
        if any(pattern.search(text) for pattern in patterns)
    }


def mentions_flow_test(text: str) -> bool:
    return bool(_FLOW_TEST_WORDS.search(text))


def _normal(text: str) -> str:
    return re.sub(r"\s+", "", text).lower().removesuffix(":")


def _label_end(words: tuple[Word, ...], start: int, label: str) -> int | None:
    """Index after the label if the words from `start` spell it, else None."""
    joined = ""
    for index in range(start, len(words)):
        joined += words[index].text.lower()
        candidate = joined.removesuffix(":")
        if candidate == label:
            return index + 1
        if not label.startswith(joined):
            return None
    return None


class HeaderFields(Record):
    """Raw header values used for filing. None means blank or not found."""

    job_number: str | None
    site: str | None
    test_date: str | None
    flags: tuple[Flag, ...]


def _value_after(pdf: PdfText, label: str, stops: tuple[str, ...]) -> tuple[bool, str | None]:
    """(label found, value). The value runs to the next known label on the line."""
    for line in pdf.lines:
        for start in range(len(line.words)):
            end = _label_end(line.words, start, label)
            if end is None:
                continue
            value: list[str] = []
            for index in range(end, len(line.words)):
                if any(_label_end(line.words, index, stop) for stop in stops):
                    break
                value.append(line.words[index].text)
            return True, " ".join(value) or None
    return False, None


def read_header(pdf: PdfText, template: Template) -> HeaderFields:
    stops = tuple(_normal(label) for label in LABELS[template])
    values: dict[str, str | None] = {}
    flags: list[Flag] = []
    for field, label in HEADER_LABELS[template].items():
        found, values[field] = _value_after(pdf, _normal(label), stops)
        if not found:
            flags.append(
                Flag(
                    code=LABEL_NOT_FOUND,
                    severity=Severity.ADVISORY,
                    field=field,
                    observed=f"label '{label}' not found",
                    message=f"{label}: label not found on the form, so the value was not read",
                )
            )
    return HeaderFields(
        job_number=values["job_number"],
        site=values["site"],
        test_date=values["test_date"],
        flags=tuple(flags),
    )
