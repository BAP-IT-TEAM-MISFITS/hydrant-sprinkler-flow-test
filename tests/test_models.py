"""Domain model invariants."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from hsft.models import (
    FlowAtPressure,
    FlowTest,
    FormKind,
    Measurement,
    Provenance,
    ReportReadings,
    SprinklerRow,
    Template,
)

SHA = "0" * 64


def _provenance() -> Provenance:
    return Provenance(adapter="test", message_id=None, sha256=SHA, ref=None)


def _report() -> ReportReadings:
    return ReportReadings(
        static_pressure=Measurement(),
        flowing_pressure=Measurement(),
        result=FlowAtPressure(),
        towns_mains_pressure=Measurement(),
    )


def test_measurement_blank_and_computed() -> None:
    assert Measurement().is_blank
    assert Measurement(raw="  ").is_blank
    assert not Measurement(raw="x L/s").is_blank
    assert not Measurement(value=Decimal("1"), unit="L/min").is_blank


def test_template_belongs_to_its_kind() -> None:
    assert Template.HYDRANT_REPORT.kind is FormKind.HYDRANT
    assert Template.SPRINKLER_SHEET.kind is FormKind.SPRINKLER
    assert Template.SPRINKLER_TEST.kind is FormKind.SPRINKLER


def test_provenance_needs_a_sha256() -> None:
    with pytest.raises(ValidationError):
        Provenance(adapter="test", message_id=None, sha256="abc", ref=None)


def test_kind_must_match_template() -> None:
    with pytest.raises(ValidationError, match="template"):
        FlowTest(
            kind=FormKind.SPRINKLER,
            template=Template.HYDRANT_REPORT,
            report=_report(),
            provenance=_provenance(),
        )


def test_report_templates_need_report_readings_and_no_rows() -> None:
    with pytest.raises(ValidationError, match="report"):
        FlowTest(kind=FormKind.HYDRANT, template=Template.HYDRANT_REPORT, provenance=_provenance())
    with pytest.raises(ValidationError, match="rows"):
        FlowTest(
            kind=FormKind.SPRINKLER,
            template=Template.SPRINKLER_TEST,
            report=_report(),
            sprinkler_rows=(SprinklerRow(inches_hg=1),),
            provenance=_provenance(),
        )


def test_sprinkler_sheet_has_rows_and_no_report() -> None:
    sheet = FlowTest(
        kind=FormKind.SPRINKLER,
        template=Template.SPRINKLER_SHEET,
        sprinkler_rows=(SprinklerRow(inches_hg=1),),
        provenance=_provenance(),
    )
    assert sheet.duty.is_blank
    with pytest.raises(ValidationError, match="report"):
        FlowTest(
            kind=FormKind.SPRINKLER,
            template=Template.SPRINKLER_SHEET,
            report=_report(),
            provenance=_provenance(),
        )


def test_models_are_immutable() -> None:
    with pytest.raises(ValidationError):
        Measurement().raw = "changed"  # type: ignore[misc]
