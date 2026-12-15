"""Step 27 suggestion: is the demand point strictly below every tested supply curve?

Rule (Ian, Q4; Macky, 13 Dec 2026): the demand must sit below every supply curve tested, with no
margin; not enough data is an automatic fail. Curve pressure between readings is linearly
interpolated (UNVERIFIED against Ian's sheet). Curves are never extended past their readings.
The result is a suggestion only; Ian signs the verdict.
"""

from collections.abc import Sequence
from decimal import Context, Decimal
from enum import StrEnum
from itertools import pairwise

from hsft.models import Flag, FlowAtPressure, Record, Severity
from hsft.units import FLOW_UNIT, PRESSURE_UNIT, present

DISCLAIMER = "SUGGESTION ONLY. Ian signs the verdict."

# A pass needs the margin (curve pressure minus demand pressure) strictly above 0 on every tested
# curve. Demand exactly on a curve fails and is flagged BOUNDARY_EQUAL as INFO (Macky, 15 Dec
# 2026). The margin is reported headroom only, never a tolerance.

NO_DATA = "NO_DATA"
BOUNDARY_EQUAL = "BOUNDARY_EQUAL"
CURVE_STOPS_SHORT = "CURVE_STOPS_SHORT"
CURVE_STARTS_ABOVE_DEMAND = "CURVE_STARTS_ABOVE_DEMAND"
CURVE_SUSPECT = "CURVE_SUSPECT"
UNTESTED_SUPPLY = "UNTESTED_SUPPLY"
PUMP_CURVE_MISSING = "PUMP_CURVE_MISSING"

_PRECISION = Context(prec=28)


class Suggestion(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"


class CurvePoint(Record):
    flow_l_per_min: Decimal
    pressure_kpa: Decimal


class SupplyCurve(Record):
    """One water supply tested, such as the town main, pump 1 or pump 2."""

    name: str
    is_pump: bool = False
    points: tuple[CurvePoint, ...] = ()


class CurveAssessment(Record):
    name: str
    is_pump: bool
    suggestion: Suggestion
    curve_pressure_kpa: Decimal | None
    margin_kpa: Decimal | None
    flags: tuple[Flag, ...]


class VerdictSuggestion(Record):
    suggestion: Suggestion
    reason: str | None
    margin_kpa: Decimal | None
    governing_curve: str | None
    curves: tuple[CurveAssessment, ...]
    flags: tuple[Flag, ...]
    mapping_confirmed: bool | None = None


def _flag(code: str, severity: Severity, curve: str | None, message: str) -> Flag:
    return Flag(code=code, severity=severity, field=curve, observed=curve, message=message)


def _pressure_at(points: Sequence[CurvePoint], flow: Decimal) -> Decimal:
    """Pressure at `flow`, which must lie within the readings. Duplicates use the lower pressure."""
    at_flow = [point.pressure_kpa for point in points if point.flow_l_per_min == flow]
    if at_flow:
        return min(at_flow)
    for low, high in pairwise(points):
        if low.flow_l_per_min < flow < high.flow_l_per_min:
            rise = _PRECISION.multiply(
                high.pressure_kpa - low.pressure_kpa, flow - low.flow_l_per_min
            )
            run = high.flow_l_per_min - low.flow_l_per_min
            return low.pressure_kpa + _PRECISION.divide(rise, run)
    raise ValueError("flow is outside the curve readings")


def _is_suspect(points: Sequence[CurvePoint]) -> bool:
    return any(
        low.flow_l_per_min == high.flow_l_per_min or high.pressure_kpa > low.pressure_kpa
        for low, high in pairwise(points)
    )


def _assess(curve: SupplyCurve, demand_flow: Decimal, demand_pressure: Decimal) -> CurveAssessment:
    points = sorted(curve.points, key=lambda point: (point.flow_l_per_min, point.pressure_kpa))
    flags: list[Flag] = []
    if _is_suspect(points):
        flags.append(
            _flag(
                CURVE_SUSPECT,
                Severity.ADVISORY,
                curve.name,
                "duplicate flow readings or pressure rising with flow",
            )
        )

    def fail_without_margin(code: str, message: str) -> CurveAssessment:
        flags.append(_flag(code, Severity.BLOCKING, curve.name, message))
        return CurveAssessment(
            name=curve.name,
            is_pump=curve.is_pump,
            suggestion=Suggestion.FAIL,
            curve_pressure_kpa=None,
            margin_kpa=None,
            flags=tuple(flags),
        )

    if demand_flow > points[-1].flow_l_per_min:
        return fail_without_margin(
            CURVE_STOPS_SHORT, "the curve stops below the demand flow; it is never extended"
        )
    if demand_flow < points[0].flow_l_per_min:
        return fail_without_margin(
            CURVE_STARTS_ABOVE_DEMAND, "the curve starts above the demand flow"
        )

    curve_pressure = _pressure_at(points, demand_flow)
    margin = curve_pressure - demand_pressure
    if margin == 0:
        message = "demand sits exactly on the curve, which is a fail"
        flags.append(_flag(BOUNDARY_EQUAL, Severity.INFO, curve.name, message))
    return CurveAssessment(
        name=curve.name,
        is_pump=curve.is_pump,
        suggestion=Suggestion.PASS if margin > 0 else Suggestion.FAIL,
        curve_pressure_kpa=curve_pressure,
        margin_kpa=margin,
        flags=tuple(flags),
    )


def _margin(detail: CurveAssessment) -> Decimal:
    return detail.margin_kpa if detail.margin_kpa is not None else Decimal("Infinity")


def _demand_point(demand: FlowAtPressure) -> tuple[Decimal, Decimal] | None:
    flow, pressure = demand.flow, demand.pressure
    if flow.value is None or pressure.value is None:
        return None
    if flow.unit != FLOW_UNIT or pressure.unit != PRESSURE_UNIT:
        return None
    return flow.value, pressure.value


def suggest_verdict(
    demand: FlowAtPressure, curves: Sequence[SupplyCurve], pumps_fitted: bool | None = None
) -> VerdictSuggestion:
    """Suggest PASS or FAIL for a demand point against the supply curves tested."""
    flags = [
        _flag(UNTESTED_SUPPLY, Severity.INFO, curve.name, "no readings for this supply; ignored")
        for curve in curves
        if not curve.points
    ]
    tested = [curve for curve in curves if curve.points]
    if pumps_fitted and not any(curve.is_pump for curve in tested):
        flags.append(
            _flag(
                PUMP_CURVE_MISSING,
                Severity.BLOCKING,
                None,
                "the form says pumps are fitted but no pump curve has readings",
            )
        )

    point = _demand_point(demand)
    if point is None or not tested:
        why = "demand missing or unreadable" if point is None else "no supply curve was tested"
        flags.append(_flag(NO_DATA, Severity.BLOCKING, None, f"{why}: automatic fail"))
        return VerdictSuggestion(
            suggestion=Suggestion.FAIL,
            reason=NO_DATA,
            margin_kpa=None,
            governing_curve=None,
            curves=(),
            flags=tuple(flags),
        )

    assessments = tuple(_assess(curve, *point) for curve in tested)
    with_margin = [detail for detail in assessments if detail.margin_kpa is not None]
    governing = min(with_margin, key=_margin, default=None)
    passed = all(detail.suggestion is Suggestion.PASS for detail in assessments)
    return VerdictSuggestion(
        suggestion=Suggestion.PASS if passed else Suggestion.FAIL,
        reason=None,
        margin_kpa=governing.margin_kpa if governing else None,
        governing_curve=governing.name if governing else None,
        curves=assessments,
        flags=tuple(flags) + tuple(flag for detail in assessments for flag in detail.flags),
    )


def render(result: VerdictSuggestion) -> list[str]:
    """Plain-text lines for the review packet. Always carries the disclaimer."""
    lines: list[str] = []
    if result.mapping_confirmed is False:
        lines.append("CURVE MAPPING not confirmed by Ian (PROPOSED_UNCONFIRMED).")
    lines.append(DISCLAIMER)
    reason = f" ({result.reason})" if result.reason else ""
    lines.append(f"Suggestion: {result.suggestion}{reason}")
    margin = present(result.margin_kpa) or "none"
    lines.append(f"Margin: {margin} kPa; governing curve: {result.governing_curve or 'none'}")
    for detail in result.curves:
        at = present(detail.curve_pressure_kpa) or "n/a"
        lines.append(
            f"  {detail.name}: {detail.suggestion}, curve pressure at demand {at} kPa, "
            f"margin {present(detail.margin_kpa) or 'none'} kPa"
        )
    lines.extend(f"  [{flag.severity}] {flag.code}: {flag.message}" for flag in result.flags)
    return lines
