"""A. Sprinkler flow from inches of mercury, 50 mm annubar only."""

from decimal import Decimal

import pytest

from hsft.flow import sprinkler_flow
from hsft.models import Severity
from hsft.units import FLOW_UNIT, present


@pytest.mark.parametrize(
    ("inches_hg", "expected"),
    [(1, "213.1"), (4, "426.2"), (9, "639.3"), (16, "852.4")],
)
def test_50mm_annubar_golden_values(inches_hg: int, expected: str) -> None:
    result = sprinkler_flow(inches_hg=inches_hg, annubar_mm=50)
    assert result.flow.value == Decimal(expected)
    assert result.flow.unit == FLOW_UNIT
    assert result.flags == ()


def test_value_is_exact_and_rounded_only_for_presentation() -> None:
    result = sprinkler_flow(inches_hg=2, annubar_mm=50)
    assert result.flow.value == Decimal("213.1") * Decimal(2).sqrt()
    assert present(result.flow.value) == "301.4"


def test_blank_inches_gives_blank_flow_not_zero() -> None:
    result = sprinkler_flow(inches_hg=None, annubar_mm=50)
    assert result.flow.value is None
    assert result.flow.is_blank
    assert result.flags == ()


@pytest.mark.parametrize("annubar_mm", [80, 150])
def test_other_annubar_sizes_give_no_flow(annubar_mm: int) -> None:
    result = sprinkler_flow(inches_hg=4, annubar_mm=annubar_mm)
    assert result.flow.value is None
    [flag] = result.flags
    assert flag.code == "UNSUPPORTED_ANNUBAR_SIZE"
    assert flag.observed == str(annubar_mm)
    assert flag.severity is Severity.BLOCKING


def test_missing_annubar_size_gives_no_flow() -> None:
    result = sprinkler_flow(inches_hg=4, annubar_mm=None)
    assert result.flow.value is None
    assert [flag.code for flag in result.flags] == ["ANNUBAR_SIZE_MISSING"]


def test_negative_inches_is_a_programming_error() -> None:
    with pytest.raises(ValueError, match="inches of mercury"):
        sprinkler_flow(inches_hg=-1, annubar_mm=50)


def test_presentation_of_blank_is_empty() -> None:
    assert present(None) == ""
