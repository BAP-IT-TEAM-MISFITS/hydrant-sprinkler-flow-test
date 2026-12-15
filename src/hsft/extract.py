"""Reading a form PDF into a FlowTest. The pilot's FormExtractor; a future field app or GoFormz
API adapter would write the same record.

Values are read next to their printed labels (`hsft.forms`); the sprinkler sheet readings table is
read by column, under its printed column headings. A label or column that cannot be found, and a
value that cannot be read, is a flag; nothing is guessed, defaulted or carried over.
"""

import hashlib
import re
from typing import Final, Literal, Protocol

from hsft.flow import sprinkler_flow
from hsft.forms import (
    BELOW_DISTANCE,
    EDGE_TOLERANCE,
    LABEL_NOT_FOUND,
    WRAP_DISTANCE,
    find_label,
    job_from_form_name,
    label_end,
    line_has_label,
    normal_label,
    read_labelled,
    templates_in,
)
from hsft.models import (
    Flag,
    FlowAtPressure,
    FlowTest,
    Measurement,
    Photo,
    Provenance,
    Record,
    ReportReadings,
    Severity,
    SprinklerRow,
    Template,
)
from hsft.parsing import (
    AMBIGUOUS_VALUE,
    UNPARSEABLE_VALUE,
    mentions_with_pump,
    parse_annubar_mm,
    parse_date_au,
    parse_flow_at_pressure,
    parse_measurement,
    parse_number,
)
from hsft.pdf_text import Box, PdfText, TextLine, Word, read_pdf_photos, read_pdf_text
from hsft.units import Quantity

TABLE_NOT_FOUND = "TABLE_NOT_FOUND"
TABLE_COLUMN_NOT_FOUND = "TABLE_COLUMN_NOT_FOUND"
TABLE_VALUE_OUTSIDE_ROW = "TABLE_VALUE_OUTSIDE_ROW"
UNLABELLED_ENTRY = "UNLABELLED_ENTRY"

ROWS = "sprinkler_rows"
INCHES_COLUMN: Final = "Inches of mercury"
# The large printed units between the sheet's two duty boxes.
DUTY_UNITS: Final = "L/M @ KPA"
# The sheet's printed Pumps options; each has its tick box just to its right.
PUMP_OPTIONS: Final = {"yes": True, "no": False}
OPTION_BOX_GAP: Final = 20.0
# Words may start a little left of the printed column heading.
COLUMN_TOLERANCE: Final = 2.0
# Stacked headings (GoFormz): heading lines from this far above the "Inches" word to this far
# below it; words on one line this close (points) or overlapping across lines are one heading.
HEADING_ABOVE: Final = 8.0
HEADING_BELOW: Final = 16.0
HEADING_WORD_GAP: Final = 4.0
# A reading belongs to the row whose printed number is level with it, within this (points).
ROW_DISTANCE: Final = 6.0
_ROW_NUMBER = re.compile(r"^\d{1,2}$")

ColumnKind = Literal["pressure", "flow", "number"]
# (printed heading, SprinklerRow field, how to read it). Units are those printed in the heading.
SHEET_COLUMNS: Final[tuple[tuple[str, str, ColumnKind], ...]] = (
    ("Discharge KPA", "discharge_kpa", "pressure"),
    ("Pump 1 discharge KPA", "pump1_discharge_kpa", "pressure"),
    ("Pump 1 suction KPA", "pump1_suction_kpa", "pressure"),
    ("Pump 2 discharge KPA", "pump2_discharge_kpa", "pressure"),
    ("Pump 2 suction KPA", "pump2_suction_kpa", "pressure"),
    ("Engine temp", "engine_temp", "number"),
    ("Oil pressure KPA", "oil_pressure_kpa", "pressure"),
    ("RPM's", "rpm", "number"),
    ("Flow rate L/M", "flow_rate_on_form", "flow"),
)

SHEET_FIELDS: Final[dict[str, tuple[str, ...]]] = {
    "job_number": ("Job #",),
    "site": ("Site",),
    "test_date": ("Date",),
    "annubar_mm": ("Annubar size",),
    "probe": ("Probe",),
    "pumps": ("Pumps",),
    "duty": ("Duty requirements (L/M @ KPA)",),
}


def _report_fields(subject: str) -> dict[str, tuple[str, ...]]:
    return {
        "job_number": ("Job number",),
        "site": ("Site / address",),
        "test_date": ("Date",),
        "testers": ("Name of tester",),
        # GoFormz wording: no brackets on the duty label, "disadvantage" without the "d".
        "duty": (
            f"System duty requirements (as per {subject} block plan)",
            f"System duty requirements as per {subject} block plan",
        ),
        "report.count_on_site": (f"Number of {subject}s located on site",),
        "report.elevation_of_highest": (f"Elevation of highest {subject} from booster",),
        "report.most_disadvantaged_location": (
            f"Location of most hydraulically disadvantaged {subject}",
            f"Location of most hydraulically disadvantage {subject}",
        ),
        "report.towns_mains_pressure": ("Towns mains pressure at booster",),
        "report.flow_orifice_size": ("Flow orifice size", "Flow oriface size"),
        "report.static_pressure": (f"Pressure at {subject} (static)",),
        "report.flowing_pressure": (f"Pressure at {subject} (flowing)",),
        "report.result": ("Result",),
    }


class Extraction(Record):
    """A FlowTest, the flags raised while reading it, and photo bytes keyed by sha256."""

    test: FlowTest
    flags: tuple[Flag, ...]
    images: dict[str, bytes]


class FormExtractor(Protocol):
    def extract(
        self, data: bytes, template: Template, provenance: Provenance, form_name: str | None = None
    ) -> Extraction: ...


def _flag(code: str, field: str, observed: str, message: str, severity: Severity) -> Flag:
    return Flag(code=code, severity=severity, field=field, observed=observed, message=message)


def _parse_pumps(raw: str | None) -> tuple[bool | None, tuple[Flag, ...]]:
    if raw is None or not raw.strip():
        return None, ()
    text = raw.strip().lower()
    if text in {"yes", "y", "true"}:
        return True, ()
    if text in {"no", "n", "none", "nil", "false"}:
        return False, ()
    if text.isdigit():
        return int(text) > 0, ()
    message = "expected yes, no or a number of pumps"
    return None, (_flag(UNPARSEABLE_VALUE, "pumps", raw, message, Severity.ADVISORY),)


def _option_box(pdf: PdfText, line: TextLine, word: Word) -> Box | None:
    """The tick box just to the right of a printed option, level with it."""
    return next(
        (
            box
            for box in pdf.boxes
            if box.page == line.page
            and box.top <= line.top <= box.bottom
            and 0 <= box.x0 - word.x1 <= OPTION_BOX_GAP
        ),
        None,
    )


def _pumps_from_boxes(pdf: PdfText) -> tuple[bool | None, tuple[Flag, ...]] | None:
    """Pumps as GoFormz prints it: YES and NO under the Pumps label, each with a tick box. None
    when the form has no such boxes. No box ticked is blank; both ticked is flagged."""
    found = find_label(pdf, "Pumps")
    if found is None:
        return None
    at, start, _ = found
    label = pdf.lines[at]
    column = label.words[start].x0 - EDGE_TOLERANCE
    ticked: dict[bool, bool] = {}
    for line in pdf.lines[at:]:
        if line.page != label.page or line.top - label.top > BELOW_DISTANCE:
            break
        for word in line.words:
            option = PUMP_OPTIONS.get(word.text.lower())
            if option is not None and word.x0 >= column:
                box = _option_box(pdf, line, word)
                if box is not None:
                    ticked[option] = box.ticked
    if not ticked:
        return None
    chosen = [option for option, tick in ticked.items() if tick]
    if len(chosen) > 1:
        message = "both YES and NO are ticked"
        return None, (_flag(AMBIGUOUS_VALUE, "pumps", "YES and NO", message, Severity.ADVISORY),)
    return (chosen[0] if chosen else None), ()


def _text(value: str | None) -> str | None:
    return value.strip() if value and value.strip() else None


# --- Sprinkler sheet readings table -------------------------------------------------------------


def _column_positions(words: tuple[Word, ...]) -> dict[str, float]:
    """x0 of each printed heading found on one line; longest headings claim their words first."""
    headings = {INCHES_COLUMN: normal_label(INCHES_COLUMN)} | {
        field: normal_label(label) for label, field, _ in SHEET_COLUMNS
    }
    candidates = [
        (end - start, start, end, field)
        for field, label in headings.items()
        for start in range(len(words))
        if (end := label_end(words, start, label)) is not None
    ]
    used: set[int] = set()
    positions: dict[str, float] = {}
    for _, start, end, field in sorted(candidates, key=lambda item: -item[0]):
        span = set(range(start, end))
        if field in positions or span & used:
            continue
        used |= span
        positions[field] = words[start].x0
    return positions


def _headings() -> dict[str, str]:
    return {normal_label(INCHES_COLUMN): INCHES_COLUMN} | {
        normal_label(label): field for label, field, _ in SHEET_COLUMNS
    }


def _same_heading(one: tuple[int, Word], other: tuple[int, Word]) -> bool:
    (line, word), (other_line, other_word) = one, other
    if line == other_line:
        gap = max(word.x0, other_word.x0) - min(word.x1, other_word.x1)
        return gap <= HEADING_WORD_GAP
    return word.x0 < other_word.x1 and other_word.x0 < word.x1


def _stacked_positions(band: list[tuple[int, TextLine]]) -> dict[str, float]:
    """Headings printed over several lines: words grouped into columns (overlapping across lines
    or a word space apart on one line), each column read top to bottom."""
    clusters: list[list[tuple[int, Word]]] = []
    for item in sorted(
        ((at, word) for at, line in band for word in line.words), key=lambda item: item[1].x0
    ):
        joined = [cluster for cluster in clusters if any(_same_heading(item, o) for o in cluster)]
        clusters = [cluster for cluster in clusters if cluster not in joined]
        clusters.append([entry for cluster in joined for entry in cluster] + [item])
    headings = _headings()
    positions: dict[str, float] = {}
    for cluster in clusters:
        words = sorted(cluster, key=lambda entry: (entry[0], entry[1].x0))
        field = headings.get(normal_label(" ".join(word.text for _, word in words)))
        if field is not None and field not in positions:
            positions[field] = min(word.x0 for _, word in words)
    return positions


def _stacked_header(pdf: PdfText, at: int) -> tuple[int, dict[str, float]] | None:
    """The table header when its headings are stacked; at is a line with the word "Inches"."""
    anchor_line = pdf.lines[at]
    anchor = next((word for word in anchor_line.words if word.text.lower() == "inches"), None)
    if anchor is None:
        return None
    band: list[tuple[int, TextLine]] = []
    for index, line in enumerate(pdf.lines):
        if line.page != anchor_line.page or line.top < anchor_line.top - HEADING_ABOVE:
            continue
        first = line.words[0]
        row_number = _ROW_NUMBER.match(first.text) and first.x0 < anchor.x1
        if line.top > anchor_line.top + HEADING_BELOW or (index > at and row_number):
            break
        band.append((index, line))
    positions = _stacked_positions(band)
    if INCHES_COLUMN not in positions:
        return None
    return band[-1][0], positions


def _table_header(pdf: PdfText) -> tuple[int, dict[str, float]] | None:
    """(index of the last header line, x0 of each heading found): headings on one line first,
    then headings stacked over several lines."""
    for index, line in enumerate(pdf.lines):
        positions = _column_positions(line.words)
        if INCHES_COLUMN in positions:
            return index, positions
    for index in range(len(pdf.lines)):
        stacked = _stacked_header(pdf, index)
        if stacked is not None:
            return stacked
    return None


def _column_of(word: Word, positions: dict[str, float]) -> str | None:
    columns = sorted(positions.items(), key=lambda item: item[1])
    owner = [field for field, x0 in columns if x0 <= word.x0 + COLUMN_TOLERANCE]
    return owner[-1] if owner and owner[-1] != INCHES_COLUMN else None


def _read_cell(
    raw: str | None, kind: ColumnKind, field: str
) -> tuple[Measurement, tuple[Flag, ...]]:
    if kind == "pressure":
        return parse_measurement(raw, Quantity.PRESSURE, field, default_unit="kPa")
    if kind == "flow":
        return parse_measurement(raw, Quantity.FLOW, field, default_unit="L/M")
    return parse_number(raw, field)


def _read_table(
    pdf: PdfText, annubar_mm: int | None
) -> tuple[tuple[SprinklerRow, ...], tuple[Flag, ...]]:
    header = _table_header(pdf)
    if header is None:
        message = "the readings table (Inches of mercury) was not found"
        return (), (_flag(TABLE_NOT_FOUND, ROWS, "no table", message, Severity.ADVISORY),)
    start, positions = header
    flags = [
        _flag(
            TABLE_COLUMN_NOT_FOUND,
            f"{ROWS}.{field}",
            f"column '{label}' not found",
            f"{label}: column not found, so its readings were not read",
            Severity.ADVISORY,
        )
        for label, field, _ in SHEET_COLUMNS
        if field not in positions
    ]
    others = [x0 for field, x0 in positions.items() if field != INCHES_COLUMN]
    first_value_x = min(others) if others else float("inf")
    header_page = pdf.lines[start].page
    below = [line for line in pdf.lines[start + 1 :] if line.page == header_page]
    numbers = [
        (line.top, int(line.words[0].text))
        for line in below
        if _ROW_NUMBER.match(line.words[0].text)
        and line.words[0].x0 + COLUMN_TOLERANCE < first_value_x
    ]
    if not numbers:
        return (), tuple(flags)
    cells: dict[int, dict[str, list[str]]] = {}
    for line in below:
        if line.top > numbers[-1][0] + ROW_DISTANCE:
            break
        placed = [(field, word) for word in line.words if (field := _column_of(word, positions))]
        if not placed:
            continue
        nearest = min(range(len(numbers)), key=lambda at: abs(numbers[at][0] - line.top))
        if abs(numbers[nearest][0] - line.top) > ROW_DISTANCE:
            text = " ".join(word.text for _, word in placed)
            message = f"readings between two table rows were not read: {text}"
            flags.append(_flag(TABLE_VALUE_OUTSIDE_ROW, ROWS, text, message, Severity.BLOCKING))
            continue
        for field, word in placed:
            cells.setdefault(nearest, {}).setdefault(field, []).append(word.text)
    rows: list[SprinklerRow] = []
    for at, (_, inches) in enumerate(numbers):
        row_cells = {field: " ".join(words) for field, words in cells.get(at, {}).items()}
        if not row_cells:
            continue
        values: dict[str, Measurement] = {}
        for _, field, kind in SHEET_COLUMNS:
            name = f"{ROWS}[inches_hg={inches}].{field}"
            values[field], cell_flags = _read_cell(row_cells.get(field), kind, name)
            flags.extend(cell_flags)
        flow = sprinkler_flow(inches, annubar_mm).flow
        rows.append(SprinklerRow(inches_hg=inches, flow_l_per_min=flow, **values))
    return tuple(rows), tuple(flags)


# --- Extractor ----------------------------------------------------------------------------------


def _unlabelled(pdf: PdfText, template: Template) -> tuple[tuple[str, ...], tuple[Flag, ...]]:
    entries = tuple(
        line.text
        for line in pdf.lines
        if not templates_in(line.text) and not line_has_label(line.words, template)
    )
    flags = tuple(
        _flag(
            UNLABELLED_ENTRY,
            "unlabelled_entries",
            entry,
            "text with no label; kept for Ian, never used",
            Severity.INFO,
        )
        for entry in entries
    )
    return entries, flags


# --- Sprinkler sheet duty -----------------------------------------------------------------------


def _duty_boxes(pdf: PdfText) -> tuple[str | None, str | None] | None:
    """The sheet duty as GoFormz prints it: a flow box left of the large printed "L/M @ KPA" and a
    pressure box right of it, in another font, on lines near the units. None when the printed
    units are not on the form."""
    units = normal_label(DUTY_UNITS)
    for line in pdf.lines:
        for start in range(len(line.words)):
            end = label_end(line.words, start, units)
            if end is None:
                continue
            font, left, right = line.words[start].font, line.words[start].x0, line.words[end - 1].x1
            near = [
                word
                for other in pdf.lines
                if other.page == line.page and abs(other.top - line.top) <= WRAP_DISTANCE
                for word in other.words
                if word.font != font
            ]
            flow = [word.text for word in near if word.x1 <= left + EDGE_TOLERANCE]
            pressure = [word.text for word in near if word.x0 >= right - EDGE_TOLERANCE]
            return " ".join(flow) or None, " ".join(pressure) or None
    return None


def _boxed_duty(
    flow_raw: str | None, pressure_raw: str | None
) -> tuple[FlowAtPressure, tuple[Flag, ...]]:
    """Each box is read in the unit printed between them. One blank box leaves that part unread,
    which the completeness check reports; it is never filled in."""
    if flow_raw is None and pressure_raw is None:
        return FlowAtPressure(), ()
    flow, flow_flags = parse_measurement(flow_raw, Quantity.FLOW, "duty", default_unit="L/M")
    pressure, pressure_flags = parse_measurement(
        pressure_raw, Quantity.PRESSURE, "duty", default_unit="KPA"
    )
    raw = " ".join(f"{flow_raw or ''} L/M @ {pressure_raw or ''} KPA".split())
    return FlowAtPressure(raw=raw, flow=flow, pressure=pressure), flow_flags + pressure_flags


class PdfFormExtractor:
    """Text-layer PDFs (pdfplumber). No OCR: a scanned form has no values to read. form_name is
    the form's original file name (GoFormz names start with the job number, decision D38)."""

    def extract(
        self, data: bytes, template: Template, provenance: Provenance, form_name: str | None = None
    ) -> Extraction:
        pdf = read_pdf_text(data)
        sheet = template is Template.SPRINKLER_SHEET
        fields = SHEET_FIELDS if sheet else _report_fields(template.kind.value)
        raw, label_flags = read_labelled(pdf, template, fields)
        flags: list[Flag] = list(label_flags)

        test_date, date_flags = parse_date_au(raw["test_date"], "test_date")
        flags.extend(date_flags)
        duty, duty_flags = (
            parse_flow_at_pressure(raw["duty"], "duty", "L/M", "KPA")
            if sheet
            else parse_flow_at_pressure(raw["duty"], "duty")
        )
        if sheet and raw["duty"] is None and (boxes := _duty_boxes(pdf)) is not None:
            duty, duty_flags = _boxed_duty(*boxes)
            flags = [flag for flag in flags if (flag.code, flag.field) != (LABEL_NOT_FOUND, "duty")]
        flags.extend(duty_flags)
        job_number, job_flags = job_from_form_name(template, _text(raw["job_number"]), form_name)
        flags.extend(job_flags)

        common = {
            "job_number": job_number,
            "kind": template.kind,
            "template": template,
            "test_date": test_date,
            "site": _text(raw["site"]),
            "duty": duty,
            "provenance": provenance,
        }
        images: dict[str, bytes] = {}
        if sheet:
            annubar, annubar_flags = parse_annubar_mm(raw["annubar_mm"], "annubar_mm")
            pumps, pump_flags = _parse_pumps(raw["pumps"])
            if raw["pumps"] is None and (ticked := _pumps_from_boxes(pdf)) is not None:
                pumps, pump_flags = ticked
            rows, table_flags = _read_table(pdf, annubar)
            flags.extend((*annubar_flags, *pump_flags, *table_flags))
            test = FlowTest.model_validate(
                {
                    **common,
                    "annubar_mm": annubar,
                    "probe": _text(raw["probe"]),
                    "pumps": pumps,
                    "sprinkler_rows": rows,
                }
            )
        else:
            report, report_flags = self._report(raw)
            flags.extend(report_flags)
            photos: list[Photo] = []
            for index, image in enumerate(read_pdf_photos(data)):
                photo = Photo(index=index, sha256=hashlib.sha256(image).hexdigest())
                photos.append(photo)
                images[photo.sha256] = image
            unlabelled: tuple[str, ...] = ()
            if template is Template.SPRINKLER_TEST:
                unlabelled, unlabelled_flags = _unlabelled(pdf, template)
                flags.extend(unlabelled_flags)
            tester = _text(raw["testers"])
            test = FlowTest.model_validate(
                {
                    **common,
                    "testers": (tester,) if tester else (),
                    "report": report,
                    "photos": tuple(photos),
                    "unlabelled_entries": unlabelled,
                }
            )
        return Extraction(test=test, flags=tuple(flags), images=images)

    @staticmethod
    def _report(raw: dict[str, str | None]) -> tuple[ReportReadings, tuple[Flag, ...]]:
        flags: list[Flag] = []
        pressures: dict[str, Measurement] = {}
        for name in ("static_pressure", "flowing_pressure", "towns_mains_pressure"):
            field = f"report.{name}"
            pressures[name], found = parse_measurement(raw[field], Quantity.PRESSURE, field)
            flags.extend(found)
        result: FlowAtPressure
        result, result_flags = parse_flow_at_pressure(raw["report.result"], "report.result")
        flags.extend(result_flags)
        with_pump = any(
            mentions_with_pump(raw[field])
            for field in ("report.static_pressure", "report.flowing_pressure", "report.result")
        )
        readings = ReportReadings(
            static_pressure=pressures["static_pressure"],
            flowing_pressure=pressures["flowing_pressure"],
            towns_mains_pressure=pressures["towns_mains_pressure"],
            result=result,
            with_pump=with_pump,
            count_on_site=_text(raw["report.count_on_site"]),
            elevation_of_highest=_text(raw["report.elevation_of_highest"]),
            most_disadvantaged_location=_text(raw["report.most_disadvantaged_location"]),
            flow_orifice_size=_text(raw["report.flow_orifice_size"]),
        )
        return readings, tuple(flags)
