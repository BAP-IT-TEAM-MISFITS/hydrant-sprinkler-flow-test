"""Form templates: printed titles, field labels, and reading header values next to their labels.

Labels are the printed field labels recorded in the HSFT vault field lists. A value is the text to
the right of its label on the same printed line, up to the next known label. When that is empty,
GoFormz layouts put the filled-in value, in another font than the printed label, either just
above and below the label line (a wrapped value) or under the label in its column. A label that
cannot be found is a flag, never a guessed value.
"""

import math
import re
from collections.abc import Mapping
from enum import StrEnum
from typing import Final

from hsft.models import Flag, Record, Severity, Template
from hsft.pdf_text import PdfText, TextLine, Word

LABEL_NOT_FOUND = "LABEL_NOT_FOUND"
JOB_FROM_FORM_NAME = "JOB_FROM_FORM_NAME"
# A GoFormz form name starts with the job number and " - " ("900808 - REDMEN HYDRANT ...").
_FORM_NAME_JOB = re.compile(r"^\s*(\d{5,})\s+-\s")
# A wrapped value's lines lie within this distance (points) of the label line.
WRAP_DISTANCE: Final = 8.0
# A value under its label lies within this distance (points) below the label line.
BELOW_DISTANCE: Final = 36.0
# Words may start a little left of the printed label or column edge.
EDGE_TOLERANCE: Final = 2.0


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
    # GoFormz prints this title over two lines, with "Redmen" only in the logo image.
    Template.SPRINKLER_SHEET: (
        re.compile(r"\b(?:redmen\s+)?sprinkler\s+flow\s+testing\s+sheet\b", re.IGNORECASE),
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
        f"System duty requirements as per {subject} block plan",
        f"Number of {subject}s located on site",
        f"Elevation of highest {subject} from booster",
        f"Location of most hydraulically disadvantaged {subject}",
        f"Location of most hydraulically disadvantage {subject}",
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


def normal_label(text: str) -> str:
    """Spaces and case ignored, a closing colon dropped, a curly apostrophe read as straight."""
    return re.sub(r"\s+", "", text).lower().replace("\u2019", "'").removesuffix(":")


def label_end(words: tuple[Word, ...], start: int, label: str) -> int | None:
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


def label_not_found(field: str, label: str) -> Flag:
    return Flag(
        code=LABEL_NOT_FOUND,
        severity=Severity.ADVISORY,
        field=field,
        observed=f"label '{label}' not found",
        message=f"{label}: label not found on the form, so the value was not read",
    )


def find_label(pdf: PdfText, label: str) -> tuple[int, int, int] | None:
    """(line index, first word, index after the label) where the label is first printed."""
    key = normal_label(label)
    for at, line in enumerate(pdf.lines):
        for start in range(len(line.words)):
            end = label_end(line.words, start, key)
            if end is not None:
                return at, start, end
    return None


def _next_label_x(words: tuple[Word, ...], end: int, stops: tuple[str, ...]) -> float:
    """Where the next known label on the line starts, or infinity."""
    for index in range(end, len(words)):
        if any(label_end(words, index, stop) for stop in stops):
            return words[index].x0
    return math.inf


def _value_around(pdf: PdfText, at: int, start: int, end: int, right: float) -> str | None:
    """A value not on the label's line: in another font than the label, either wrapped just above
    and below the label line to its right, or under the label in its column. Printed text in the
    label's font under the label ends the field, so printed options are never read as its value."""
    line = pdf.lines[at]
    label_font = line.words[start].font

    def values(other: TextLine, left: float) -> list[Word]:
        return [w for w in other.words if left <= w.x0 < right - EDGE_TOLERANCE]

    after_label = line.words[end - 1].x1 - EDGE_TOLERANCE
    wrapped = [
        word.text
        for other in pdf.lines
        if other is not line
        and other.page == line.page
        and abs(other.top - line.top) <= WRAP_DISTANCE
        for word in values(other, after_label)
        if word.font != label_font
    ]
    if wrapped:
        return " ".join(wrapped)

    column = line.words[start].x0 - EDGE_TOLERANCE
    for other in pdf.lines[at + 1 :]:
        if other.page != line.page or other.top - line.top > BELOW_DISTANCE:
            break
        under = values(other, column)
        if any(word.font == label_font for word in under):
            break
        if under:
            return " ".join(word.text for word in under)
    return None


def _value_after(pdf: PdfText, label: str, stops: tuple[str, ...]) -> tuple[bool, str | None]:
    """(label found, value). The value runs to the next known label on the line; when there is
    none there, it is read around or under the label."""
    for at, line in enumerate(pdf.lines):
        for start in range(len(line.words)):
            end = label_end(line.words, start, label)
            if end is None:
                continue
            value: list[str] = []
            for index in range(end, len(line.words)):
                if any(label_end(line.words, index, stop) for stop in stops):
                    break
                value.append(line.words[index].text)
            if value:
                return True, " ".join(value)
            right = _next_label_x(line.words, end, stops)
            return True, _value_around(pdf, at, start, end, right)
    return False, None


def line_has_label(words: tuple[Word, ...], template: Template) -> bool:
    labels = [normal_label(label) for label in LABELS[template]]
    return any(label_end(words, start, label) for start in range(len(words)) for label in labels)


def read_labelled(
    pdf: PdfText, template: Template, fields: Mapping[str, tuple[str, ...]]
) -> tuple[dict[str, str | None], tuple[Flag, ...]]:
    """Raw value per field; each field lists its label and any printed variants."""
    stops = tuple(normal_label(label) for label in LABELS[template])
    values: dict[str, str | None] = {}
    flags: list[Flag] = []
    for field, labels in fields.items():
        found = False
        for label in labels:
            found, values[field] = _value_after(pdf, normal_label(label), stops)
            if found:
                break
        if not found:
            flags.append(label_not_found(field, labels[0]))
    return values, tuple(flags)


def job_from_form_name(
    template: Template, job_number: str | None, form_name: str | None
) -> tuple[str | None, tuple[Flag, ...]]:
    """Decision D38 (Macky, 15 Dec 2026): when the hydrant report's job number field is blank,
    the job number at the start of its GoFormz form name, with a visible advisory flag. It never
    blocks. Any other form, a filled field or a name not starting that way: unchanged."""
    if job_number or template is not Template.HYDRANT_REPORT or form_name is None:
        return job_number, ()
    match = _FORM_NAME_JOB.match(form_name)
    if match is None:
        return job_number, ()
    flag = Flag(
        code=JOB_FROM_FORM_NAME,
        severity=Severity.ADVISORY,
        field="job_number",
        observed=form_name,
        message="job number taken from form name",
    )
    return match.group(1), (flag,)


def read_header(pdf: PdfText, template: Template) -> HeaderFields:
    fields = {field: (label,) for field, label in HEADER_LABELS[template].items()}
    values, flags = read_labelled(pdf, template, fields)
    return HeaderFields(
        job_number=values["job_number"],
        site=values["site"],
        test_date=values["test_date"],
        flags=flags,
    )
