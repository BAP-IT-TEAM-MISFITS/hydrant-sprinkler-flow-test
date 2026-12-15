"""Sprinkler flow from the annubar reading in inches of mercury."""

from dataclasses import dataclass
from decimal import Context, Decimal

from hsft.models import Flag, Measurement, Severity
from hsft.units import FLOW_UNIT

UNSUPPORTED_ANNUBAR_SIZE = "UNSUPPORTED_ANNUBAR_SIZE"
ANNUBAR_SIZE_MISSING = "ANNUBAR_SIZE_MISSING"

# flow (L/min) = coefficient x sqrt(inches of mercury). Only the 50 mm coefficient is on record
# (Ian's graphing workbook); other sizes get no calculated flow until a source of record gives one.
ANNUBAR_FLOW_COEFFICIENTS: dict[int, Decimal] = {50: Decimal("213.1")}

_PRECISION = Context(prec=28)


@dataclass(frozen=True)
class FlowResult:
    flow: Measurement
    flags: tuple[Flag, ...]


def sprinkler_flow(inches_hg: int | None, annubar_mm: int | None) -> FlowResult:
    """Calculate flow for one readings row. A blank reading gives a blank flow, never zero."""
    if inches_hg is not None and inches_hg < 0:
        raise ValueError("inches of mercury cannot be negative")
    if annubar_mm is None:
        return FlowResult(
            Measurement(),
            (
                Flag(
                    code=ANNUBAR_SIZE_MISSING,
                    severity=Severity.BLOCKING,
                    field="annubar_mm",
                    message="annubar size is blank, so flow cannot be calculated",
                ),
            ),
        )
    coefficient = ANNUBAR_FLOW_COEFFICIENTS.get(annubar_mm)
    if coefficient is None:
        return FlowResult(
            Measurement(),
            (
                Flag(
                    code=UNSUPPORTED_ANNUBAR_SIZE,
                    severity=Severity.BLOCKING,
                    field="annubar_mm",
                    observed=str(annubar_mm),
                    message="no flow coefficient on record for this annubar size",
                ),
            ),
        )
    if inches_hg is None:
        return FlowResult(Measurement(), ())
    root = Decimal(inches_hg).sqrt(context=_PRECISION)
    return FlowResult(Measurement(value=_PRECISION.multiply(coefficient, root), unit=FLOW_UNIT), ())
