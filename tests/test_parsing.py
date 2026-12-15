"""B. Unit, flow-at-pressure, annubar and date parsing.

Sample strings keep the formats seen on the forms with made-up numbers.
"""

from datetime import date
from decimal import Decimal

import pytest

from hsft.parsing import (
    mentions_with_pump,
    parse_annubar_mm,
    parse_date_au,
    parse_flow_at_pressure,
    parse_measurement,
)
from hsft.units import FLOW_UNIT, PRESSURE_UNIT, Quantity


@pytest.mark.parametrize(
    ("raw", "flow_l_per_min", "pressure_kpa"),
    [
        ("12L/sec @ 650 kpa", "720", "650"),
        ("315 L/M @ 280 KPA", "315", "280"),
        ("6.5 L/s at 340 kPa", "390", "340"),
        ("10.4 Litres per second at 230kpa", "624.0", "230"),
        ("1040 L/M @650kpa", "1040", "650"),
        ("310. L/min @ 270. kPa", "310", "270"),
        ("1100l/m @ 790kpa", "1100", "790"),
    ],
)
def test_flow_at_pressure_formats(raw: str, flow_l_per_min: str, pressure_kpa: str) -> None:
    value, flags = parse_flow_at_pressure(raw, field="duty")
    assert flags == ()
    assert value.raw == raw
    assert value.flow.value == Decimal(flow_l_per_min)
    assert value.flow.unit == FLOW_UNIT
    assert value.pressure.value == Decimal(pressure_kpa)
    assert value.pressure.unit == PRESSURE_UNIT


def test_flow_keeps_raw_text_of_each_part() -> None:
    value, _ = parse_flow_at_pressure("6.5 L/s at 340 kPa", field="duty")
    assert value.flow.raw == "6.5 L/s"
    assert value.pressure.raw == "340 kPa"


@pytest.mark.parametrize("raw", ["", "   ", None])
def test_blank_flow_at_pressure(raw: str | None) -> None:
    value, flags = parse_flow_at_pressure(raw, field="duty")
    assert value.is_blank
    assert value.flow.value is None
    assert value.pressure.value is None
    assert flags == ()


def test_flow_at_pressure_without_separator_is_flagged_and_kept() -> None:
    value, flags = parse_flow_at_pressure("12 L/s", field="duty")
    assert value.raw == "12 L/s"
    assert not value.is_blank
    assert value.flow.value is None
    assert [(flag.code, flag.field, flag.observed) for flag in flags] == [
        ("UNPARSEABLE_VALUE", "duty", "12 L/s")
    ]


def test_garbage_value_keeps_raw_and_flags() -> None:
    value, flags = parse_measurement("x L/s", Quantity.FLOW, field="duty")
    assert value.value is None
    assert value.raw == "x L/s"
    assert [flag.code for flag in flags] == ["UNPARSEABLE_VALUE"]


def test_empty_string_is_blank_without_flags() -> None:
    value, flags = parse_measurement("", Quantity.PRESSURE, field="static")
    assert value.is_blank
    assert flags == ()


def test_missing_unit_is_flagged_not_guessed() -> None:
    value, flags = parse_measurement("850", Quantity.PRESSURE, field="towns mains")
    assert value.value is None
    assert value.raw == "850"
    assert [flag.code for flag in flags] == ["UNIT_MISSING"]


def test_unit_from_column_header_is_used() -> None:
    value, flags = parse_measurement(
        "850", Quantity.PRESSURE, field="discharge", default_unit="kPa"
    )
    assert value.value == Decimal("850")
    assert value.unit == PRESSURE_UNIT
    assert flags == ()


def test_unsupported_unit_is_flagged() -> None:
    value, flags = parse_measurement("8 bar", Quantity.PRESSURE, field="static")
    assert value.value is None
    assert [flag.code for flag in flags] == ["UNSUPPORTED_UNIT"]


def test_wrong_quantity_is_flagged() -> None:
    value, flags = parse_measurement("12 L/s", Quantity.PRESSURE, field="static")
    assert value.value is None
    assert [flag.code for flag in flags] == ["UNIT_MISMATCH"]


def test_two_values_are_ambiguous() -> None:
    value, flags = parse_measurement("650 kPa / 550 kPa", Quantity.PRESSURE, field="static")
    assert value.value is None
    assert [flag.code for flag in flags] == ["AMBIGUOUS_VALUE"]


def test_pressure_with_pump_note_parses_and_is_detected() -> None:
    value, flags = parse_measurement("1150 Kpa (with pump)", Quantity.PRESSURE, field="static")
    assert value.value == Decimal("1150")
    assert flags == ()
    assert mentions_with_pump("1150 Kpa (with pump)")
    assert not mentions_with_pump("1150 kPa")
    assert not mentions_with_pump(None)


def test_flow_at_pressure_uses_header_units_when_none_written() -> None:
    value, flags = parse_flow_at_pressure(
        "500 @ 300", field="duty", default_flow_unit="L/M", default_pressure_unit="KPA"
    )
    assert (value.flow.value, value.pressure.value) == (Decimal(500), Decimal(300))
    assert flags == ()


def test_written_units_win_over_header_units() -> None:
    value, _ = parse_flow_at_pressure(
        "10 L/s @ 300 kPa", field="duty", default_flow_unit="L/M", default_pressure_unit="KPA"
    )
    assert value.flow.value == Decimal(600)


@pytest.mark.parametrize(("raw", "expected"), [("-15 kPa", "-15"), ("-20", "-20")])
def test_minus_sign_is_kept_not_dropped(raw: str, expected: str) -> None:
    value, flags = parse_measurement(raw, Quantity.PRESSURE, field="suction", default_unit="kPa")
    assert value.value == Decimal(expected)
    assert flags == ()


@pytest.mark.parametrize("raw", ["7 20 kpa", "720 kpa 3", "650-700 kpa", "6 60kpa (with pump)"])
def test_bare_number_beside_the_value_is_ambiguous(raw: str) -> None:
    value, flags = parse_measurement(raw, Quantity.PRESSURE, field="static")
    assert value.value is None
    assert value.raw == raw
    assert [flag.code for flag in flags] == ["AMBIGUOUS_VALUE"]


def test_bare_number_in_flow_at_pressure_is_ambiguous() -> None:
    value, flags = parse_flow_at_pressure("7.5L/s @ 3 60kpa", field="report.result")
    assert value.flow.value == Decimal("450.0")
    assert value.pressure.value is None
    assert [flag.code for flag in flags] == ["AMBIGUOUS_VALUE"]


def test_extra_count_after_pressure_is_not_ambiguous() -> None:
    value, flags = parse_measurement("640 kPa / 1 hydrant", Quantity.PRESSURE, field="static")
    assert value.value == Decimal("640")
    assert flags == ()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("02-12-2026", date(2026, 12, 2)),
        ("2/12/2026", date(2026, 12, 2)),
        ("13-01-2026", date(2026, 1, 13)),
    ],
)
def test_dates_are_day_first(raw: str, expected: date) -> None:
    assert parse_date_au(raw, field="date") == (expected, ())


@pytest.mark.parametrize("raw", ["01-13-2026", "2026-12-02", "31-02-2026", "soon"])
def test_dates_that_are_not_valid_day_first_are_flagged(raw: str) -> None:
    parsed, flags = parse_date_au(raw, field="date")
    assert parsed is None
    assert [(flag.code, flag.observed) for flag in flags] == [("DATE_UNPARSEABLE", raw)]


def test_blank_date_is_none_without_flags() -> None:
    assert parse_date_au("", field="date") == (None, ())


def test_annubar_with_unit() -> None:
    assert parse_annubar_mm("50mm", field="annubar") == (50, ())


def test_annubar_without_unit_is_read_as_mm_and_noted() -> None:
    size, flags = parse_annubar_mm("80", field="annubar")
    assert size == 80
    assert [flag.code for flag in flags] == ["UNIT_NOT_WRITTEN"]


def test_annubar_with_extra_text_is_noted() -> None:
    size, flags = parse_annubar_mm("150. SECONDARY PUMP", field="annubar")
    assert size == 150
    assert [flag.code for flag in flags] == ["UNIT_NOT_WRITTEN", "EXTRA_TEXT"]


@pytest.mark.parametrize(
    ("raw", "code"), [("big", "UNPARSEABLE_VALUE"), ("2 inch", "UNSUPPORTED_UNIT")]
)
def test_annubar_unreadable(raw: str, code: str) -> None:
    size, flags = parse_annubar_mm(raw, field="annubar")
    assert size is None
    assert [flag.code for flag in flags] == [code]


def test_annubar_blank() -> None:
    assert parse_annubar_mm(None, field="annubar") == (None, ())
