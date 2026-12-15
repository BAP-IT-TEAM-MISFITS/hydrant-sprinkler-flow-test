"""Supply curves built from a FlowTest through mappings/curves.toml (PROPOSED_UNCONFIRMED)."""

from decimal import Decimal
from pathlib import Path

import pytest

from hsft.curves import (
    DISCHARGE_BESIDE_PUMP_READING,
    PROPOSED_UNCONFIRMED,
    CurveMapping,
    curves_for,
    load_curve_mapping,
    suggest_for_flow_test,
)
from hsft.models import (
    FlowAtPressure,
    FlowTest,
    FormKind,
    Measurement,
    Provenance,
    ReportReadings,
    Severity,
    SprinklerRow,
    Template,
)
from hsft.parsing import parse_flow_at_pressure
from hsft.units import PRESSURE_UNIT
from hsft.verdict import DISCLAIMER, NO_DATA, Suggestion, SupplyCurve, render
from tests._scan import REPO_ROOT

PROVENANCE = Provenance(adapter="test", message_id=None, sha256="0" * 64, ref=None)


@pytest.fixture(scope="module")
def mapping() -> CurveMapping:
    return load_curve_mapping(REPO_ROOT / "mappings" / "curves.toml")


def kpa(value: int) -> Measurement:
    return Measurement(value=Decimal(value), unit=PRESSURE_UNIT, raw=f"{value}")


def duty(text: str) -> FlowAtPressure:
    parsed, flags = parse_flow_at_pressure(text, field="duty")
    assert flags == ()
    return parsed


def sheet(annubar_mm: int | None, rows: tuple[SprinklerRow, ...], pumps: bool | None) -> FlowTest:
    return FlowTest(
        kind=FormKind.SPRINKLER,
        template=Template.SPRINKLER_SHEET,
        duty=duty("500 L/M @ 300 KPA"),
        sprinkler_rows=rows,
        annubar_mm=annubar_mm,
        pumps=pumps,
        provenance=PROVENANCE,
    )


def report(static: int, result: str | None, with_pump: bool = False) -> FlowTest:
    parsed_result = duty(result) if result else FlowAtPressure()
    return FlowTest(
        kind=FormKind.HYDRANT,
        template=Template.HYDRANT_REPORT,
        duty=duty("9 L/s @ 250 kPa"),
        report=ReportReadings(
            static_pressure=kpa(static),
            flowing_pressure=Measurement(),
            result=parsed_result,
            towns_mains_pressure=Measurement(),
            with_pump=with_pump,
        ),
        provenance=PROVENANCE,
    )


PUMP_SHEET_ROWS = (
    SprinklerRow(inches_hg=1, discharge_kpa=kpa(700)),
    SprinklerRow(inches_hg=4, pump1_discharge_kpa=kpa(650)),
    SprinklerRow(inches_hg=9, pump1_discharge_kpa=kpa(600)),
    SprinklerRow(inches_hg=13),
)


def test_mapping_ships_unconfirmed(mapping: CurveMapping) -> None:
    assert mapping.sprinkler_sheet.status == PROPOSED_UNCONFIRMED
    assert mapping.report.status == PROPOSED_UNCONFIRMED


def test_mapping_rejects_unknown_columns(tmp_path: Path) -> None:
    bad = tmp_path / "curves.toml"
    bad.write_text(
        '[sprinkler_sheet]\nstatus = "PROPOSED_UNCONFIRMED"\n'
        '[[sprinkler_sheet.curves]]\nname = "x"\npressure_column = "rpm"\npump = false\n'
        '[report]\nstatus = "PROPOSED_UNCONFIRMED"\ntown_main_name = "t"\npump_name = "p"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="pressure_column"):
        load_curve_mapping(bad)


def points(curves: tuple[SupplyCurve, ...]) -> dict[str, list[tuple[Decimal, Decimal]]]:
    return {
        curve.name: [(point.flow_l_per_min, point.pressure_kpa) for point in curve.points]
        for curve in curves
    }


def test_sprinkler_sheet_columns_become_curves(mapping: CurveMapping) -> None:
    curves, flags, confirmed = curves_for(sheet(50, PUMP_SHEET_ROWS, pumps=False), mapping)
    assert flags == ()
    assert confirmed is False
    assert points(curves) == {
        "town main": [(Decimal("213.1"), Decimal(700))],
        "pump 1": [(Decimal("426.2"), Decimal(650)), (Decimal("639.3"), Decimal(600))],
        "pump 2": [],
    }
    assert {curve.name: curve.is_pump for curve in curves}["pump 1"]


@pytest.mark.parametrize("pumps", [False, None])
def test_plain_discharge_stays_town_main_unless_pumps_is_yes(
    mapping: CurveMapping, pumps: bool | None
) -> None:
    curves, _, _ = curves_for(sheet(50, PUMP_SHEET_ROWS, pumps=pumps), mapping)
    assert points(curves)["town main"] == [(Decimal("213.1"), Decimal(700))]


def test_with_pumps_plain_discharge_goes_under_pump_1(mapping: CurveMapping) -> None:
    # Ian's workbook for the trial job: the only reading in the 1" row, under DISCHARGE KPA, is
    # pump 1's first point when Pumps is YES.
    curves, flags, _ = curves_for(sheet(50, PUMP_SHEET_ROWS, pumps=True), mapping)
    assert flags == ()
    assert points(curves) == {
        "town main": [],
        "pump 1": [
            (Decimal("213.1"), Decimal(700)),
            (Decimal("426.2"), Decimal(650)),
            (Decimal("639.3"), Decimal(600)),
        ],
        "pump 2": [],
    }


def test_with_pumps_a_row_with_both_readings_stays_as_printed_and_is_flagged(
    mapping: CurveMapping,
) -> None:
    rows = (SprinklerRow(inches_hg=1, discharge_kpa=kpa(700), pump1_discharge_kpa=kpa(720)),)
    curves, flags, _ = curves_for(sheet(50, rows, pumps=True), mapping)
    assert points(curves)["town main"] == [(Decimal("213.1"), Decimal(700))]
    assert points(curves)["pump 1"] == [(Decimal("213.1"), Decimal(720))]
    [flag] = flags
    assert (flag.code, flag.severity, flag.field) == (
        DISCHARGE_BESIDE_PUMP_READING,
        Severity.ADVISORY,
        "sprinkler_rows[inches_hg=1].discharge_kpa",
    )


def test_unsupported_annubar_gives_no_curve_and_no_data(mapping: CurveMapping) -> None:
    result = suggest_for_flow_test(sheet(80, PUMP_SHEET_ROWS, pumps=True), mapping)
    assert result.suggestion is Suggestion.FAIL
    assert result.reason == NO_DATA
    assert "UNSUPPORTED_ANNUBAR_SIZE" in [flag.code for flag in result.flags]


def test_report_curve_runs_from_static_to_result(mapping: CurveMapping) -> None:
    [curve], flags, _ = curves_for(report(600, "10 L/s @ 300 kPa"), mapping)
    assert flags == ()
    assert (curve.name, curve.is_pump) == ("town main", False)
    assert [(p.flow_l_per_min, p.pressure_kpa) for p in curve.points] == [
        (Decimal(0), Decimal(600)),
        (Decimal(600), Decimal(300)),
    ]


def test_report_with_pump_is_the_pump_curve(mapping: CurveMapping) -> None:
    [curve], _, _ = curves_for(report(900, "10 L/s @ 700 kPa", with_pump=True), mapping)
    assert (curve.name, curve.is_pump) == ("pump", True)


def test_blank_result_leaves_a_curve_that_stops_short(mapping: CurveMapping) -> None:
    result = suggest_for_flow_test(report(600, None), mapping)
    assert result.suggestion is Suggestion.FAIL
    assert [flag.code for flag in result.flags] == ["CURVE_STOPS_SHORT"]


def test_unconfirmed_mapping_is_named_on_the_first_line(mapping: CurveMapping) -> None:
    result = suggest_for_flow_test(report(600, "10 L/s @ 300 kPa"), mapping)
    assert result.suggestion is Suggestion.PASS
    lines = render(result)
    assert "not confirmed by Ian" in lines[0]
    assert DISCLAIMER in lines
