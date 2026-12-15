"""Parse free-text form values. Never guess: anything unclear keeps its raw text and gets a flag."""

import re
from datetime import date
from decimal import Decimal

from hsft.models import Flag, FlowAtPressure, Measurement, Severity
from hsft.units import CANONICAL_UNIT, UNIT_ALIASES, Quantity

UNPARSEABLE_VALUE = "UNPARSEABLE_VALUE"
UNIT_MISSING = "UNIT_MISSING"
UNIT_MISMATCH = "UNIT_MISMATCH"
UNSUPPORTED_UNIT = "UNSUPPORTED_UNIT"
AMBIGUOUS_VALUE = "AMBIGUOUS_VALUE"
DATE_UNPARSEABLE = "DATE_UNPARSEABLE"
UNIT_NOT_WRITTEN = "UNIT_NOT_WRITTEN"
EXTRA_TEXT = "EXTRA_TEXT"

Flags = tuple[Flag, ...]

_NUMBER = r"(?<![\d.])-?\d+(?:\.\d+)?"
_UNITS = "|".join(re.escape(unit) for unit in sorted(UNIT_ALIASES, key=len, reverse=True))
# A number followed by a unit the forms use; a stray full stop after the number is allowed.
_VALUE_WITH_UNIT = re.compile(rf"({_NUMBER})\.?\s*({_UNITS})(?![a-z])", re.IGNORECASE)
# A number, and the word straight after it if there is one.
_NUMBER_AND_WORD = re.compile(rf"({_NUMBER})\.?(?:\s*([a-z]+))?", re.IGNORECASE)
_FLOW_PRESSURE_SEPARATOR = re.compile(r"\s*@\s*|\s+at\s+", re.IGNORECASE)
_DATE_DAY_FIRST = re.compile(r"^(\d{1,2})[-/](\d{1,2})[-/](\d{4})$")
_WITH_PUMP = re.compile(r"\bwith\s+pumps?\b", re.IGNORECASE)
_ANNUBAR = re.compile(
    r"^(\d+(?:\.\d+)?)\.?\s*(mm|millimet(?:re|er)s?)?(?![a-z])\s*(.*)$", re.IGNORECASE
)
_OTHER_LENGTH_UNIT = re.compile(r"^(?:inch(?:es)?|in|\"|cm|m|met(?:re|er)s?)\b", re.IGNORECASE)


def _is_blank(raw: str | None) -> bool:
    return raw is None or not raw.strip()


def _flag(code: str, field: str, raw: str, message: str, severity: Severity) -> Flag:
    return Flag(code=code, severity=severity, field=field, observed=raw, message=message)


def _bare_number_beside(raw: str, value: re.Match[str]) -> bool:
    """A number outside the value with no word of its own, as in "7 20 kpa" or "650-700 kpa".
    A counted thing, as in "640 kPa / 1 hydrant", has its word and is not one."""
    return any(
        number.group(2) is None and not value.start() <= number.start() < value.end()
        for number in _NUMBER_AND_WORD.finditer(raw)
    )


def parse_measurement(
    raw: str | None, quantity: Quantity, field: str, default_unit: str | None = None
) -> tuple[Measurement, Flags]:
    """Read one flow or pressure value. `default_unit` is a unit printed in the column header."""
    if raw is None or _is_blank(raw):
        return Measurement(), ()
    unread = Measurement(raw=raw)

    def problem(code: str, message: str) -> tuple[Measurement, Flags]:
        return unread, (_flag(code, field, raw, message, Severity.ADVISORY),)

    with_unit = list(_VALUE_WITH_UNIT.finditer(raw))
    matches = [m for m in with_unit if UNIT_ALIASES[m.group(2).lower()][0] is quantity]
    if len(matches) == 1 and _bare_number_beside(raw, matches[0]):
        return problem(AMBIGUOUS_VALUE, f"another number is written beside the {quantity} value")
    if len(matches) == 1:
        number, unit = matches[0].groups()
        factor = UNIT_ALIASES[unit.lower()][1]
        return Measurement(
            value=Decimal(number) * factor, unit=CANONICAL_UNIT[quantity], raw=raw
        ), ()
    if matches:
        return problem(AMBIGUOUS_VALUE, f"more than one {quantity} value")
    if with_unit:
        return problem(UNIT_MISMATCH, f"the unit written is not a {quantity} unit")

    numbers = list(_NUMBER_AND_WORD.finditer(raw))
    if not numbers:
        return problem(UNPARSEABLE_VALUE, f"no {quantity} value could be read")
    if len(numbers) > 1:
        return problem(AMBIGUOUS_VALUE, f"more than one number for one {quantity} value")
    number, word = numbers[0].groups()
    if word:
        return problem(UNSUPPORTED_UNIT, f"unit {word!r} is not supported for {quantity}")
    if default_unit is None:
        return problem(UNIT_MISSING, f"no unit written for this {quantity} value")
    default_quantity, factor = UNIT_ALIASES[default_unit.lower()]
    if default_quantity is not quantity:
        raise ValueError(f"default unit {default_unit!r} is not a {quantity} unit")
    return Measurement(value=Decimal(number) * factor, unit=CANONICAL_UNIT[quantity], raw=raw), ()


def parse_number(raw: str | None, field: str) -> tuple[Measurement, Flags]:
    """Read one plain number with no unit, such as engine temperature or RPM."""
    if raw is None or _is_blank(raw):
        return Measurement(), ()
    numbers = re.findall(_NUMBER, raw)
    if len(numbers) == 1 and re.fullmatch(rf"\s*{_NUMBER}\s*", raw):
        return Measurement(value=Decimal(numbers[0]), raw=raw), ()
    message = "expected one number" if numbers else "no number could be read"
    code = AMBIGUOUS_VALUE if len(numbers) > 1 else UNPARSEABLE_VALUE
    return Measurement(raw=raw), (_flag(code, field, raw, message, Severity.ADVISORY),)


def parse_flow_at_pressure(
    raw: str | None,
    field: str,
    default_flow_unit: str | None = None,
    default_pressure_unit: str | None = None,
) -> tuple[FlowAtPressure, Flags]:
    """Read a "flow @ pressure" entry such as the duty or the hydrant Result.

    Default units are the units printed in the field label, such as "(L/M @ KPA)".
    """
    if raw is None or _is_blank(raw):
        return FlowAtPressure(), ()
    parts = _FLOW_PRESSURE_SEPARATOR.split(raw.strip(), maxsplit=1)
    if len(parts) != 2:
        message = "expected a flow and a pressure joined by '@' or 'at'"
        return FlowAtPressure(raw=raw), (
            _flag(UNPARSEABLE_VALUE, field, raw, message, Severity.ADVISORY),
        )
    flow, flow_flags = parse_measurement(parts[0], Quantity.FLOW, field, default_flow_unit)
    pressure, pressure_flags = parse_measurement(
        parts[1], Quantity.PRESSURE, field, default_pressure_unit
    )
    return FlowAtPressure(raw=raw, flow=flow, pressure=pressure), flow_flags + pressure_flags


def parse_date_au(raw: str | None, field: str) -> tuple[date | None, Flags]:
    """Read an Australian day-first date (dd-mm-yyyy or dd/mm/yyyy). Never month-first."""
    if raw is None or _is_blank(raw):
        return None, ()
    match = _DATE_DAY_FIRST.match(raw.strip())
    if match:
        day, month, year = (int(part) for part in match.groups())
        try:
            return date(year, month, day), ()
        except ValueError:
            pass
    message = "expected a valid day-first date, dd-mm-yyyy"
    return None, (_flag(DATE_UNPARSEABLE, field, raw, message, Severity.ADVISORY),)


def parse_annubar_mm(raw: str | None, field: str) -> tuple[int | None, Flags]:
    """Read the annubar size in mm. A bare number is read as mm and noted."""
    if raw is None or _is_blank(raw):
        return None, ()
    match = _ANNUBAR.match(raw.strip())
    if match is None or "." in match.group(1):
        return None, (
            _flag(
                UNPARSEABLE_VALUE, field, raw, "no annubar size could be read", Severity.ADVISORY
            ),
        )
    number, unit, rest = match.groups()
    if not unit and _OTHER_LENGTH_UNIT.match(rest):
        message = "annubar size is expected in mm"
        return None, (_flag(UNSUPPORTED_UNIT, field, raw, message, Severity.ADVISORY),)
    flags: list[Flag] = []
    if not unit:
        flags.append(
            _flag(UNIT_NOT_WRITTEN, field, raw, "no unit written; read as mm", Severity.INFO)
        )
    if rest:
        message = "extra text beside the annubar size"
        flags.append(_flag(EXTRA_TEXT, field, raw, message, Severity.ADVISORY))
    return int(number), tuple(flags)


def mentions_with_pump(raw: str | None) -> bool:
    """True when a pressure entry says it was read with the pump running."""
    return raw is not None and _WITH_PUMP.search(raw) is not None
