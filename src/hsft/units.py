"""Canonical units, the unit spellings the forms use, and presentation rounding.

Flow is held in L/min and pressure in kPa. Values stay exact Decimals; rounding happens only when a
value is shown to a person.
"""

from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum


class Quantity(StrEnum):
    FLOW = "flow"
    PRESSURE = "pressure"


FLOW_UNIT = "L/min"
PRESSURE_UNIT = "kPa"
CANONICAL_UNIT = {Quantity.FLOW: FLOW_UNIT, Quantity.PRESSURE: PRESSURE_UNIT}

_PER_SECOND_TO_PER_MINUTE = Decimal(60)
_SAME = Decimal(1)

# Lower-case unit spellings mapped to their quantity and the factor to the canonical unit.
UNIT_ALIASES: dict[str, tuple[Quantity, Decimal]] = {
    "litres per second": (Quantity.FLOW, _PER_SECOND_TO_PER_MINUTE),
    "liters per second": (Quantity.FLOW, _PER_SECOND_TO_PER_MINUTE),
    "litre per second": (Quantity.FLOW, _PER_SECOND_TO_PER_MINUTE),
    "liter per second": (Quantity.FLOW, _PER_SECOND_TO_PER_MINUTE),
    "l/sec": (Quantity.FLOW, _PER_SECOND_TO_PER_MINUTE),
    "l/s": (Quantity.FLOW, _PER_SECOND_TO_PER_MINUTE),
    "lps": (Quantity.FLOW, _PER_SECOND_TO_PER_MINUTE),
    "litres per minute": (Quantity.FLOW, _SAME),
    "liters per minute": (Quantity.FLOW, _SAME),
    "l/min": (Quantity.FLOW, _SAME),
    "l/m": (Quantity.FLOW, _SAME),
    "lpm": (Quantity.FLOW, _SAME),
    "kpa": (Quantity.PRESSURE, _SAME),
}


def present(value: Decimal | None, places: int = 1) -> str:
    """Format a value for people: rounded half up to `places` decimals, blank stays empty."""
    if value is None:
        return ""
    return str(value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))
