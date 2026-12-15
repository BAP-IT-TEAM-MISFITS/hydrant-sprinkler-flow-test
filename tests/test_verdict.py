"""C. Step 27 verdict suggestion on synthetic curves (flow L/min, pressure kPa)."""

import random
from decimal import Decimal

import pytest

from hsft.models import FlowAtPressure, Measurement, Severity
from hsft.parsing import parse_flow_at_pressure, parse_measurement
from hsft.units import FLOW_UNIT, PRESSURE_UNIT, Quantity
from hsft.verdict import (
    DISCLAIMER,
    NO_DATA,
    CurvePoint,
    Suggestion,
    SupplyCurve,
    VerdictSuggestion,
    render,
    suggest_verdict,
)


def demand(flow: Decimal | int | str, pressure: Decimal | int | str) -> FlowAtPressure:
    return FlowAtPressure(
        flow=Measurement(value=Decimal(flow), unit=FLOW_UNIT),
        pressure=Measurement(value=Decimal(pressure), unit=PRESSURE_UNIT),
    )


def curve(name: str, *points: tuple[int | str, int | str], pump: bool = False) -> SupplyCurve:
    return SupplyCurve(
        name=name,
        is_pump=pump,
        points=tuple(
            CurvePoint(flow_l_per_min=Decimal(q), pressure_kpa=Decimal(p)) for q, p in points
        ),
    )


CURVE_A = curve("A", (200, 500), (400, 400), (600, 300))
CURVE_B = curve("B", (200, 300), (400, 280))


def codes(result: VerdictSuggestion) -> list[str]:
    return [flag.code for flag in result.flags]


def test_demand_below_curve_passes_with_margin() -> None:
    result = suggest_verdict(demand(300, 400), [CURVE_A])
    assert result.suggestion is Suggestion.PASS
    assert result.margin_kpa == Decimal(50)
    assert result.governing_curve == "A"
    [detail] = result.curves
    assert detail.curve_pressure_kpa == Decimal(450)


def test_demand_on_the_curve_fails_and_is_flagged() -> None:
    result = suggest_verdict(demand(300, 450), [CURVE_A])
    assert result.suggestion is Suggestion.FAIL
    assert result.margin_kpa == Decimal(0)
    [flag] = [flag for flag in result.flags if flag.code == "BOUNDARY_EQUAL"]
    assert flag.severity is Severity.INFO
    assert "exactly on the curve" in flag.message
    assert "fail" in flag.message


def test_one_curve_on_the_demand_fails_even_with_another_below() -> None:
    above = curve("C", (200, 520), (400, 480))
    result = suggest_verdict(demand(300, 450), [above, CURVE_A])
    assert [detail.margin_kpa for detail in result.curves] == [Decimal(50), Decimal(0)]
    assert result.suggestion is Suggestion.FAIL
    assert result.governing_curve == "A"
    assert result.margin_kpa == Decimal(0)


def test_demand_just_below_the_curve_passes() -> None:
    result = suggest_verdict(demand(300, "449.99"), [CURVE_A])
    assert result.suggestion is Suggestion.PASS
    assert result.margin_kpa == Decimal("0.01")
    assert "BOUNDARY_EQUAL" not in codes(result)


def test_demand_above_curve_fails() -> None:
    result = suggest_verdict(demand(300, 451), [CURVE_A])
    assert result.suggestion is Suggestion.FAIL
    assert result.margin_kpa == Decimal(-1)


def test_every_tested_curve_must_pass() -> None:
    result = suggest_verdict(demand(300, 400), [CURVE_A, CURVE_B])
    assert result.suggestion is Suggestion.FAIL
    assert result.margin_kpa == Decimal(-110)
    assert result.governing_curve == "B"


def test_curve_that_stops_short_fails_without_margin() -> None:
    result = suggest_verdict(demand(700, 100), [CURVE_A])
    assert result.suggestion is Suggestion.FAIL
    assert result.margin_kpa is None
    assert codes(result) == ["CURVE_STOPS_SHORT"]


def test_curve_that_starts_above_demand_fails_without_margin() -> None:
    result = suggest_verdict(demand(100, 100), [CURVE_A])
    assert result.suggestion is Suggestion.FAIL
    assert result.margin_kpa is None
    assert codes(result) == ["CURVE_STARTS_ABOVE_DEMAND"]


def test_units_are_converted_before_comparing() -> None:
    form_demand, flags = parse_flow_at_pressure("14 L/s @ 210 kPa", field="duty")
    assert flags == ()
    tested = []
    for flow_text, pressure in (("0 L/s", 700), ("3.5 L/s", 520), ("7 L/s", 360)):
        flow, _ = parse_measurement(flow_text, Quantity.FLOW, field="curve")
        assert flow.value is not None
        tested.append((str(flow.value), pressure))
    result = suggest_verdict(form_demand, [curve("town main", *tested)])
    assert result.suggestion is Suggestion.FAIL
    assert codes(result) == ["CURVE_STOPS_SHORT"]


def test_no_curves_is_no_data() -> None:
    result = suggest_verdict(demand(300, 400), [])
    assert result.suggestion is Suggestion.FAIL
    assert result.reason == NO_DATA
    assert result.margin_kpa is None
    assert codes(result) == [NO_DATA]


@pytest.mark.parametrize(
    "missing",
    [
        FlowAtPressure(),
        FlowAtPressure(raw="12 L/s", flow=Measurement(raw="12 L/s")),
        FlowAtPressure(
            flow=Measurement(value=Decimal(300), unit=FLOW_UNIT), pressure=Measurement(raw="?")
        ),
    ],
)
def test_missing_or_unreadable_demand_is_no_data(missing: FlowAtPressure) -> None:
    result = suggest_verdict(missing, [CURVE_A])
    assert result.suggestion is Suggestion.FAIL
    assert result.reason == NO_DATA
    assert result.curves == ()


def test_curve_without_readings_is_untested_and_ignored() -> None:
    result = suggest_verdict(demand(300, 400), [curve("pump 2", pump=True), CURVE_A])
    assert result.suggestion is Suggestion.PASS
    untested = [flag for flag in result.flags if flag.code == "UNTESTED_SUPPLY"]
    assert [(flag.severity, flag.observed) for flag in untested] == [(Severity.INFO, "pump 2")]


def test_only_untested_curves_is_no_data() -> None:
    result = suggest_verdict(demand(300, 400), [curve("pump 1", pump=True)])
    assert result.reason == NO_DATA
    assert codes(result) == ["UNTESTED_SUPPLY", NO_DATA]


def test_pumps_fitted_without_a_pump_curve_is_blocking() -> None:
    result = suggest_verdict(demand(300, 400), [CURVE_A], pumps_fitted=True)
    [flag] = [flag for flag in result.flags if flag.code == "PUMP_CURVE_MISSING"]
    assert flag.severity is Severity.BLOCKING


def test_no_pump_flag_when_a_pump_curve_was_tested() -> None:
    pump = curve("pump 1", (200, 500), (600, 450), pump=True)
    result = suggest_verdict(demand(300, 400), [pump], pumps_fitted=True)
    assert "PUMP_CURVE_MISSING" not in codes(result)


def test_single_point_curve_is_evaluated_only_at_its_flow() -> None:
    single = curve("town main", (300, 420))
    assert suggest_verdict(demand(300, 400), [single]).margin_kpa == Decimal(20)
    assert codes(suggest_verdict(demand(301, 400), [single])) == ["CURVE_STOPS_SHORT"]


@pytest.mark.parametrize(
    "points",
    [((200, 500), (200, 480), (400, 400)), ((200, 400), (400, 450))],
)
def test_suspect_curves_are_flagged_and_still_evaluated(
    points: tuple[tuple[int, int], ...],
) -> None:
    result = suggest_verdict(demand(300, 100), [curve("A", *points)])
    assert result.suggestion is Suggestion.PASS
    [flag] = result.flags
    assert (flag.code, flag.severity) == ("CURVE_SUSPECT", Severity.ADVISORY)


def test_duplicate_flow_uses_the_lower_pressure() -> None:
    result = suggest_verdict(demand(200, 400), [curve("A", (200, 500), (200, 480), (400, 400))])
    assert result.margin_kpa == Decimal(80)


def test_render_always_carries_the_disclaimer() -> None:
    for result in (
        suggest_verdict(demand(300, 400), [CURVE_A]),
        suggest_verdict(FlowAtPressure(), []),
    ):
        lines = render(result)
        assert DISCLAIMER in lines
        assert any(line.startswith("Suggestion: ") for line in lines)


# Property-style checks over seeded random curves (deterministic, no extra dependency).


def _random_curve(rng: random.Random, name: str) -> SupplyCurve:
    flows = sorted(rng.sample(range(0, 1000, 10), rng.randint(1, 5)))
    pressure = rng.randint(200, 900)
    points = []
    for flow in flows:
        points.append((flow, pressure))
        pressure -= rng.randint(0, 120)
    return curve(name, *points)


def _passing_curve(flow: Decimal, pressure: Decimal) -> SupplyCurve:
    return curve(
        "extra", (str(flow - 10), str(pressure + 60)), (str(flow + 10), str(pressure + 50))
    )


@pytest.mark.parametrize("seed", range(200))
def test_properties_hold_on_random_curves(seed: int) -> None:
    rng = random.Random(seed)
    curves = [_random_curve(rng, f"C{index}") for index in range(rng.randint(1, 3))]
    flow, pressure = Decimal(rng.randrange(10, 1000, 10)), Decimal(rng.randint(100, 800))
    base = suggest_verdict(demand(flow, pressure), curves)

    numeric = [detail.margin_kpa for detail in base.curves if detail.margin_kpa is not None]
    if base.margin_kpa is not None:
        assert all(base.margin_kpa <= margin for margin in numeric)

    widened = suggest_verdict(demand(flow, pressure), [*curves, _passing_curve(flow, pressure)])
    if base.suggestion is Suggestion.FAIL:
        assert widened.suggestion is Suggestion.FAIL


@pytest.mark.parametrize("seed", range(200))
def test_margin_of_zero_never_passes(seed: int) -> None:
    rng = random.Random(seed)
    curves = [_random_curve(rng, f"C{index}") for index in range(rng.randint(1, 3))]
    target = rng.choice(curves)
    first, last = target.points[0].flow_l_per_min, target.points[-1].flow_l_per_min
    flow = Decimal(rng.randint(int(first), int(last)))
    [on_target] = suggest_verdict(demand(flow, 0), [target]).curves
    assert on_target.curve_pressure_kpa is not None
    result = suggest_verdict(demand(flow, on_target.curve_pressure_kpa), curves)
    on_curve = [detail for detail in result.curves if detail.margin_kpa == 0]
    assert on_curve
    assert all(detail.suggestion is Suggestion.FAIL for detail in on_curve)
    assert result.suggestion is Suggestion.FAIL
