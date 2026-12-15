"""Build supply curves from a FlowTest using the column-to-curve mapping in mappings/curves.toml."""

import tomllib
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from hsft.flow import sprinkler_flow
from hsft.models import (
    Flag,
    FlowTest,
    Measurement,
    Record,
    ReportReadings,
    Severity,
    SprinklerRow,
    Template,
)
from hsft.units import FLOW_UNIT
from hsft.verdict import CurvePoint, SupplyCurve, VerdictSuggestion, suggest_verdict

PROPOSED_UNCONFIRMED = "PROPOSED_UNCONFIRMED"
CONFIRMED = "CONFIRMED"
DISCHARGE_BESIDE_PUMP_READING = "DISCHARGE_BESIDE_PUMP_READING"

MappingStatus = Literal["PROPOSED_UNCONFIRMED", "CONFIRMED"]
PressureColumn = Literal["discharge_kpa", "pump1_discharge_kpa", "pump2_discharge_kpa"]
PumpColumn = Literal["pump1_discharge_kpa", "pump2_discharge_kpa"]


class SheetCurve(Record):
    name: str
    pressure_column: PressureColumn
    pump: bool


class SheetMapping(Record):
    status: MappingStatus
    curves: tuple[SheetCurve, ...]
    discharge_with_pumps: PumpColumn | None = None


class ReportMapping(Record):
    status: MappingStatus
    town_main_name: str
    pump_name: str


class CurveMapping(Record):
    sprinkler_sheet: SheetMapping
    report: ReportMapping


def load_curve_mapping(path: Path) -> CurveMapping:
    """Read and validate the curve mapping file."""
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    try:
        return CurveMapping.model_validate(data)
    except ValidationError as error:
        raise ValueError(f"invalid curve mapping in {path}: {error}") from error


def place_discharge(
    row: SprinklerRow, pumps: bool | None, into: PumpColumn | None
) -> tuple[SprinklerRow, bool, tuple[Flag, ...]]:
    """(row, whether its DISCHARGE KPA reading was moved, flags). Ian's way (the trial job): when
    Pumps is YES, a plain DISCHARGE KPA reading in a row whose pump column is blank is that pump's
    reading. A row with both filled stays as printed and is flagged. Pumps NO or blank: as
    printed (NO is waiting on Ian, OPEN_ITEMS 4)."""
    plain, pump = row.discharge_kpa, None if into is None else getattr(row, into)
    if not pumps or pump is None or into is None or plain.is_blank:
        return row, False, ()
    if pump.is_blank:
        return row.model_copy(update={into: plain, "discharge_kpa": Measurement()}), True, ()
    flag = Flag(
        code=DISCHARGE_BESIDE_PUMP_READING,
        severity=Severity.ADVISORY,
        field=f"sprinkler_rows[inches_hg={row.inches_hg}].discharge_kpa",
        observed=f"{plain.raw or plain.value} and {pump.raw or pump.value}",
        message=(
            f"Pumps is YES and both DISCHARGE KPA and {into} are filled; DISCHARGE KPA stays on "
            "the town main as printed until Ian confirms"
        ),
    )
    return row, False, (flag,)


def _point(flow: Measurement, pressure: Measurement) -> CurvePoint | None:
    if flow.value is None or pressure.value is None:
        return None
    return CurvePoint(flow_l_per_min=flow.value, pressure_kpa=pressure.value)


def _sheet_curves(
    test: FlowTest, mapping: SheetMapping
) -> tuple[tuple[SupplyCurve, ...], tuple[Flag, ...]]:
    flows = []
    placed_flags: list[Flag] = []
    for printed in test.sprinkler_rows:
        row, _, flags = place_discharge(printed, test.pumps, mapping.discharge_with_pumps)
        placed_flags.extend(flags)
        flows.append((row, sprinkler_flow(row.inches_hg, test.annubar_mm).flow))
    curves = []
    for spec in mapping.curves:
        points = (_point(flow, getattr(row, spec.pressure_column)) for row, flow in flows)
        curves.append(
            SupplyCurve(
                name=spec.name,
                is_pump=spec.pump,
                points=tuple(point for point in points if point is not None),
            )
        )
    annubar_flags = sprinkler_flow(None, test.annubar_mm).flags
    return tuple(curves), annubar_flags + tuple(placed_flags)


def _report_curve(readings: ReportReadings, mapping: ReportMapping) -> SupplyCurve:
    zero_flow = Measurement(value=Decimal(0), unit=FLOW_UNIT)
    candidates = (
        _point(zero_flow, readings.static_pressure),
        _point(readings.result.flow, readings.result.pressure),
    )
    return SupplyCurve(
        name=mapping.pump_name if readings.with_pump else mapping.town_main_name,
        is_pump=readings.with_pump,
        points=tuple(point for point in candidates if point is not None),
    )


def curves_for(
    test: FlowTest, mapping: CurveMapping
) -> tuple[tuple[SupplyCurve, ...], tuple[Flag, ...], bool]:
    """Supply curves for a form, flags raised while building them, and whether Ian confirmed."""
    if test.template is Template.SPRINKLER_SHEET:
        curves, flags = _sheet_curves(test, mapping.sprinkler_sheet)
        return curves, flags, mapping.sprinkler_sheet.status == CONFIRMED
    if test.report is None:
        raise ValueError(f"{test.template} form has no report readings")
    curve = _report_curve(test.report, mapping.report)
    return (curve,), (), mapping.report.status == CONFIRMED


def suggest_for_flow_test(test: FlowTest, mapping: CurveMapping) -> VerdictSuggestion:
    """Step 27 suggestion for one form. Ian signs the verdict."""
    curves, flags, confirmed = curves_for(test, mapping)
    result = suggest_verdict(test.duty, curves, pumps_fitted=test.pumps)
    return result.model_copy(update={"flags": flags + result.flags, "mapping_confirmed": confirmed})
