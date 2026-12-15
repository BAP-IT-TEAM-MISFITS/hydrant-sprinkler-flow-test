"""Step 25: the graphing-sheet pre-fill payload (JSON) and paste block (CSV).

The pilot never writes into Ian's workbook. The payload gives the header values, the readings in
the column order of his sheet (`mappings/prefill.toml`, PROPOSED_UNCONFIRMED) and the demand
points, in the sheet's units. Blanks stay blank and are listed in `flags` with the reason; form
values the sheet has no place for are listed in `not_in_sheet` so nothing is lost. Runs only for a
form whose complete decision is recorded.
"""

import csv
import tomllib
from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Final, Literal, Self, get_args

from pydantic import Field, ValidationError, model_validator

from hsft.curves import PumpColumn, place_discharge
from hsft.extract import Extraction
from hsft.flow import sprinkler_flow
from hsft.ledger import LedgerEntry
from hsft.models import Flag, FlowAtPressure, FlowTest, Measurement, Record, Template

PROPOSED_UNCONFIRMED = "PROPOSED_UNCONFIRMED"
CONFIRMED = "CONFIRMED"

BLANK = "BLANK"
RESULT_BLANK = "RESULT_BLANK"
NO_READINGS_TABLE = "NO_READINGS_TABLE"
PREFILL_FOLDER: Final = "prefill"
ROWS = "sprinkler_rows"
_SECONDS_PER_MINUTE: Final = Decimal(60)
_CENT: Final = Decimal("0.01")

HeaderSource = Literal[
    "job_number",
    "site",
    "test_date",
    "testers",
    "annubar_mm",
    "probe",
    "pumps",
    "duty",
    "report.flow_orifice_size",
]
RowSource = Literal[
    "inches_hg",
    "flow_l_per_min",
    "discharge_kpa",
    "pump1_discharge_kpa",
    "pump1_suction_kpa",
    "pump2_discharge_kpa",
    "pump2_suction_kpa",
    "engine_temp",
    "oil_pressure_kpa",
    "rpm",
    "flow_rate_on_form",
]
ReportSource = Literal[
    "zero_flow",
    "report.static_pressure",
    "report.flowing_pressure",
    "report.towns_mains_pressure",
    "report.result.flow",
    "report.result.pressure",
]
ROW_FIELDS: Final[tuple[str, ...]] = get_args(RowSource)
REPORT_FIELDS: Final = (
    "report.static_pressure",
    "report.flowing_pressure",
    "report.towns_mains_pressure",
    "report.result",
    "report.count_on_site",
    "report.elevation_of_highest",
    "report.most_disadvantaged_location",
)
_REPORT_HEADER: Final = frozenset(
    {"job_number", "site", "test_date", "testers", "duty", "report.flow_orifice_size"}
)
ON_TEMPLATE: Final[dict[Template, frozenset[str]]] = {
    Template.SPRINKLER_SHEET: frozenset(
        {"job_number", "site", "test_date", "annubar_mm", "probe", "pumps", "duty"}
    ),
    Template.HYDRANT_REPORT: _REPORT_HEADER,
    Template.SPRINKLER_TEST: _REPORT_HEADER,
}


# --- Mapping ------------------------------------------------------------------------------------


class HeaderCell(Record):
    label: str
    source: HeaderSource | None = None


class SheetColumn(Record):
    column: str = Field(pattern=r"^[A-Z]{1,2}$")
    heading: str
    source: RowSource | None = None
    places: int | None = Field(default=None, ge=0, le=6)

    @property
    def title(self) -> str:
        return f"{self.column} {self.heading}".strip()


class HydrantRow(Record):
    label: str
    cells: dict[str, ReportSource]
    pump_cells: dict[str, ReportSource]


class DemandCell(Record):
    point: str
    cells: str
    source: Literal["duty"] | None = None


class _Layout(Record):
    status: Literal["PROPOSED_UNCONFIRMED", "CONFIRMED"]
    sheet_title: str
    paste_at: str = Field(pattern=r"^[A-Z]{1,2}[0-9]+$")
    flow_unit: Literal["L/min", "L/s"]
    header: tuple[HeaderCell, ...]
    columns: tuple[SheetColumn, ...]
    demand: tuple[DemandCell, ...]


class SprinklerLayout(_Layout):
    discharge_with_pumps: PumpColumn | None = None

    @model_validator(mode="after")
    def _pump_column_listed(self) -> Self:
        sources = {column.source for column in self.columns}
        if self.discharge_with_pumps is not None and self.discharge_with_pumps not in sources:
            raise ValueError(f"no column takes {self.discharge_with_pumps}")
        return self


class HydrantLayout(_Layout):
    rows: tuple[HydrantRow, ...]

    @model_validator(mode="after")
    def _cells_in_columns(self) -> Self:
        letters = {column.column for column in self.columns}
        for row in self.rows:
            if not ({*row.cells, *row.pump_cells} <= letters):
                raise ValueError(f"row {row.label} names a column that is not listed")
        if any(column.source for column in self.columns):
            raise ValueError("hydrant columns take their values from rows, not sources")
        return self


class PrefillMapping(Record):
    sprinkler: SprinklerLayout
    hydrant: HydrantLayout


def load_prefill_mapping(path: Path) -> PrefillMapping:
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    try:
        return PrefillMapping.model_validate(data)
    except ValidationError as error:
        raise ValueError(f"invalid pre-fill mapping in {path}: {error}") from error


# --- Payload ------------------------------------------------------------------------------------


class PrefillRefusedError(ValueError):
    """Pre-fill asked for a form without a recorded complete decision."""


class PrefillCell(Record):
    label: str
    value: str
    source: str | None


class DemandValue(Record):
    point: str
    cells: str
    flow: str
    pressure: str
    flow_unit: str
    source: str | None


class PrefillFlag(Record):
    code: str
    field: str
    reason: str


class FormValue(Record):
    field: str
    value: str


class PrefillPayload(Record):
    sha256: str
    filed_name: str | None
    job_number: str | None
    template: Template
    workbook: Literal["sprinkler", "hydrant"]
    mapping_status: str
    sheet_title: str
    paste_at: str
    flow_unit: str
    header: tuple[PrefillCell, ...]
    columns: tuple[str, ...]
    row_labels: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    demand: tuple[DemandValue, ...]
    flags: tuple[PrefillFlag, ...]
    not_on_form: tuple[str, ...]
    not_in_sheet: tuple[FormValue, ...]


# --- Values -------------------------------------------------------------------------------------


def _short(value: Decimal) -> str:
    """Exact when it has at most two decimals, otherwise rounded half up to two."""
    shown = value if value == value.quantize(_CENT) else value.quantize(_CENT, ROUND_HALF_UP)
    text = format(shown.normalize(), "f")
    return "0" if text == "-0" else text


def _number(value: Decimal | None, places: int | None = None) -> str:
    if value is None:
        return ""
    if places is not None:
        return format(value.quantize(Decimal(1).scaleb(-places), ROUND_HALF_UP), "f")
    return _short(value)


def _flow(measurement: Measurement, unit: str) -> str:
    if measurement.value is None:
        return ""
    return _short(measurement.value / _SECONDS_PER_MINUTE if unit == "L/s" else measurement.value)


def _duty_text(duty: FlowAtPressure, unit: str) -> str:
    flow, pressure = _flow(duty.flow, unit), _number(duty.pressure.value)
    return f"{flow} {unit} @ {pressure} kPa" if flow and pressure else ""


def _header_value(test: FlowTest, source: HeaderSource, unit: str) -> str:
    match source:
        case "job_number" | "site" | "probe":
            return getattr(test, source) or ""
        case "test_date":
            return test.test_date.strftime("%d-%m-%Y") if test.test_date else ""
        case "testers":
            return ", ".join(test.testers)
        case "annubar_mm":
            return f"{test.annubar_mm}mm" if test.annubar_mm is not None else ""
        case "pumps":
            return "" if test.pumps is None else f"Pumps: {'YES' if test.pumps else 'NO'}"
        case "duty":
            return _duty_text(test.duty, unit)
        case "report.flow_orifice_size":
            return (test.report.flow_orifice_size or "") if test.report else ""


def _report_value(test: FlowTest, source: ReportSource, unit: str) -> str:
    report = test.report
    if source == "zero_flow":
        return "0"
    if report is None:
        return ""
    match source:
        case "report.result.flow":
            return _flow(report.result.flow, unit)
        case "report.result.pressure":
            return _number(report.result.pressure.value)
        case _:
            return _number(getattr(report, source.removeprefix("report.")).value)


def _raw(value: object) -> str | None:
    if isinstance(value, Measurement | FlowAtPressure):
        return None if value.is_blank else (value.raw or "")
    if isinstance(value, str):
        return value or None
    return None


# --- Builder ------------------------------------------------------------------------------------


class _Builder:
    def __init__(self, extraction: Extraction, unit: str) -> None:
        self.test = extraction.test
        self.unit = unit
        self.reasons: dict[str, list[str]] = {}
        for flag in extraction.flags:
            self.reasons.setdefault(flag.field or "", []).append(f"{flag.code}: {flag.message}")
        self.flags: dict[str, PrefillFlag] = {}

    def blank(self, field: str, reason_field: str | None = None, code: str = BLANK) -> None:
        reasons = self.reasons.get(reason_field or field) or ["blank on the form"]
        self.flags.setdefault(field, PrefillFlag(code=code, field=field, reason="; ".join(reasons)))

    def note(self, field: str, code: str, reason: str) -> None:
        self.flags.setdefault(field, PrefillFlag(code=code, field=field, reason=reason))

    def header(self, cells: Iterable[HeaderCell]) -> tuple[list[PrefillCell], list[str]]:
        values: list[PrefillCell] = []
        missing: list[str] = []
        available = ON_TEMPLATE[self.test.template]
        for cell in cells:
            if cell.source is None or cell.source not in available:
                values.append(PrefillCell(label=cell.label, value="", source=None))
                missing.append(cell.label)
                continue
            value = _header_value(self.test, cell.source, self.unit)
            if not value:
                self.blank(cell.source)
            values.append(PrefillCell(label=cell.label, value=value, source=cell.source))
        return values, missing

    def demand(self, cells: Iterable[DemandCell]) -> list[DemandValue]:
        values: list[DemandValue] = []
        for cell in cells:
            flow = pressure = ""
            if cell.source == "duty":
                flow = _flow(self.test.duty.flow, self.unit)
                pressure = _number(self.test.duty.pressure.value)
                if not (flow and pressure):
                    self.blank("duty")
            values.append(
                DemandValue(
                    point=cell.point,
                    cells=cell.cells,
                    flow=flow,
                    pressure=pressure,
                    flow_unit=self.unit,
                    source=cell.source,
                )
            )
        return values

    def sprinkler_rows(self, layout: SprinklerLayout) -> list[tuple[str, ...]]:
        test = self.test
        if test.template is not Template.SPRINKLER_SHEET:
            self.note(ROWS, NO_READINGS_TABLE, f"the {test.template} form has no readings table")
            return []
        if not test.sprinkler_rows:
            self.blank(ROWS)
            return []
        rows: list[tuple[str, ...]] = []
        blank_rows: dict[str, list[str]] = {}
        for printed in test.sprinkler_rows:
            row, moved, flags = place_discharge(printed, test.pumps, layout.discharge_with_pumps)
            for flag in flags:
                self.note(flag.field or ROWS, flag.code, flag.message)
            values: list[str] = []
            for column in layout.columns:
                if column.source is None:
                    values.append("")
                elif column.source == "inches_hg":
                    values.append(str(row.inches_hg))
                else:
                    value = _number(getattr(row, column.source).value, column.places)
                    if not value and not (moved and column.source == "discharge_kpa"):
                        blank_rows.setdefault(column.source, []).append(str(row.inches_hg))
                    values.append(value)
            rows.append(tuple(values))
        for source, inches in blank_rows.items():
            reasons = [f"blank in rows (inches of mercury) {', '.join(inches)}"]
            if source == "flow_l_per_min":
                reasons += [f"{flag.code}: {flag.message}" for flag in self._annubar_flags()]
            for number in inches:
                reasons += self.reasons.get(f"{ROWS}[inches_hg={number}].{source}", [])
            self.note(f"{ROWS}.{source}", BLANK, "; ".join(reasons))
        return rows

    def _annubar_flags(self) -> tuple[Flag, ...]:
        return sprinkler_flow(None, self.test.annubar_mm).flags

    def hydrant_rows(self, layout: HydrantLayout) -> list[tuple[str, ...]]:
        report = self.test.report
        with_pump = report is not None and report.with_pump
        rows: list[tuple[str, ...]] = []
        for row in layout.rows:
            cells = row.pump_cells if with_pump else row.cells
            values: list[str] = []
            for column in layout.columns:
                source = cells.get(column.column)
                value = _report_value(self.test, source, self.unit) if source else ""
                if source and not value:
                    result = source.startswith("report.result")
                    self.blank(
                        source,
                        "report.result" if result else source,
                        RESULT_BLANK if result else BLANK,
                    )
                values.append(value)
            rows.append(tuple(values))
        return rows

    def leftovers(self, used: set[str]) -> list[FormValue]:
        test = self.test
        found: list[FormValue] = []
        for field in ROW_FIELDS:
            if field in used or field == "inches_hg":
                continue
            written = [
                f"{row.inches_hg}: {raw}"
                for row in test.sprinkler_rows
                if (raw := _raw(getattr(row, field))) and field != "flow_l_per_min"
            ]
            if written:
                found.append(FormValue(field=f"{ROWS}.{field}", value="; ".join(written)))
        if test.report is not None:
            for field in REPORT_FIELDS:
                if field in used or (
                    field == "report.result"
                    and {
                        "report.result.flow",
                        "report.result.pressure",
                    }
                    <= used
                ):
                    continue
                raw = _raw(getattr(test.report, field.removeprefix("report.")))
                if raw:
                    found.append(FormValue(field=field, value=raw))
        return found


def build_prefill(
    entry: LedgerEntry, extraction: Extraction, mapping: PrefillMapping
) -> PrefillPayload:
    if entry.decision is None or not entry.decision.complete:
        raise PrefillRefusedError("pre-fill needs a recorded complete decision from Ian")
    test = extraction.test
    if test.provenance.sha256 != entry.sha256:
        raise ValueError("the extraction is of a different form than the ledger entry")

    hydrant = test.template is Template.HYDRANT_REPORT
    layout: HydrantLayout | SprinklerLayout = mapping.hydrant if hydrant else mapping.sprinkler
    builder = _Builder(extraction, layout.flow_unit)
    header, missing = builder.header(layout.header)
    used: set[str]
    if isinstance(layout, HydrantLayout):
        rows = builder.hydrant_rows(layout)
        row_labels = tuple(row.label for row in layout.rows)
        used_cells = {column for row in layout.rows for column in (*row.cells, *row.pump_cells)}
        missing += [
            column.title
            for column in layout.columns
            if column.heading and column.column not in used_cells
        ]
        with_pump = test.report is not None and test.report.with_pump
        used = {
            source
            for row in layout.rows
            for source in (row.pump_cells if with_pump else row.cells).values()
        }
    else:
        rows = builder.sprinkler_rows(layout)
        row_labels = ()
        missing += [column.title for column in layout.columns if column.source is None]
        used = {column.source for column in layout.columns if column.source}
    demand = builder.demand(layout.demand)

    return PrefillPayload(
        sha256=entry.sha256,
        filed_name=entry.filed_name,
        job_number=test.job_number,
        template=test.template,
        workbook="hydrant" if hydrant else "sprinkler",
        mapping_status=layout.status,
        sheet_title=layout.sheet_title,
        paste_at=layout.paste_at,
        flow_unit=layout.flow_unit,
        header=tuple(header),
        columns=tuple(column.title for column in layout.columns),
        row_labels=row_labels,
        rows=tuple(rows),
        demand=tuple(demand),
        flags=tuple(builder.flags.values()),
        not_on_form=tuple(missing),
        not_in_sheet=tuple(builder.leftovers(used)),
    )


def write_prefill(payload: PrefillPayload, out_dir: Path) -> tuple[Path, Path]:
    """Write `<stem>-prefill.json` and the paste block `<stem>-prefill.csv` (rows only)."""
    folder = out_dir / PREFILL_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    stem = (payload.filed_name or payload.sha256[:16]).removesuffix(".pdf") + "-prefill"
    json_path = folder / f"{stem}.json"
    json_path.write_text(payload.model_dump_json(indent=2) + "\n", encoding="utf-8", newline="\n")
    csv_path = folder / f"{stem}.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        csv.writer(handle).writerows(payload.rows)
    return json_path, csv_path
