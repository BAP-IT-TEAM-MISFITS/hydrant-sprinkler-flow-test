"""Domain records. FlowTest knows nothing about GoFormz, PDFs or email.

Field descriptions carry the form labels as recorded in the HSFT vault field lists.
"""

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

SHA256_PATTERN = r"^[0-9a-f]{64}$"


class Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Severity(StrEnum):
    BLOCKING = "BLOCKING"
    ADVISORY = "ADVISORY"
    INFO = "INFO"


class Flag(Record):
    """Something a person should look at. Flags never decide anything."""

    code: str
    severity: Severity
    message: str
    field: str | None = None
    rule_id: str | None = None
    observed: str | None = None


class Measurement(Record):
    """A value in its canonical unit, with the raw text it came from. None means blank or unread."""

    value: Decimal | None = None
    unit: str | None = None
    raw: str | None = None

    @property
    def is_blank(self) -> bool:
        return self.value is None and (self.raw is None or not self.raw.strip())


class FlowAtPressure(Record):
    """A "flow @ pressure" entry, such as the duty or the Result field."""

    raw: str | None = None
    flow: Measurement = Field(default_factory=Measurement)
    pressure: Measurement = Field(default_factory=Measurement)

    @property
    def is_blank(self) -> bool:
        return (
            (self.raw is None or not self.raw.strip())
            and self.flow.is_blank
            and (self.pressure.is_blank)
        )


class FormKind(StrEnum):
    HYDRANT = "hydrant"
    SPRINKLER = "sprinkler"


class Template(StrEnum):
    """The three GoFormz templates seen in the samples."""

    HYDRANT_REPORT = "HYDRANT_REPORT"  # REDMEN HYDRANT FLOW TESTING REPORT
    SPRINKLER_SHEET = "SPRINKLER_SHEET"  # Redmen Sprinkler Flow Testing Sheet
    SPRINKLER_TEST = "SPRINKLER_TEST"  # REDMEN SPRINKLER FLOW TEST

    @property
    def kind(self) -> FormKind:
        return FormKind.HYDRANT if self is Template.HYDRANT_REPORT else FormKind.SPRINKLER

    @property
    def has_report_readings(self) -> bool:
        return self is not Template.SPRINKLER_SHEET


class Provenance(Record):
    """Where a record came from, so every value can be traced back to its source."""

    adapter: str
    message_id: str | None
    sha256: str = Field(pattern=SHA256_PATTERN)
    ref: str | None


class Photo(Record):
    """A photo on the form. Its bytes travel separately, keyed by sha256."""

    index: int = Field(ge=0)
    sha256: str = Field(pattern=SHA256_PATTERN)


class ReportReadings(Record):
    """Duty block and results of the hydrant report and the sprinkler test report."""

    static_pressure: Measurement = Field(
        description="Pressure at hydrant (static) / Pressure at sprinkler (static)"
    )
    flowing_pressure: Measurement = Field(
        description="Pressure at hydrant (flowing) / Pressure at sprinkler (flowing)"
    )
    result: FlowAtPressure = Field(description="Result")
    towns_mains_pressure: Measurement = Field(description="Towns mains pressure at booster")
    with_pump: bool = Field(default=False, description="Pressures noted 'with pump'")
    count_on_site: str | None = Field(
        default=None,
        description="Number of hydrants located on site / Number of sprinklers located on site",
    )
    elevation_of_highest: str | None = Field(
        default=None,
        description="Elevation of highest hydrant from booster / ... sprinkler from booster",
    )
    most_disadvantaged_location: str | None = Field(
        default=None,
        description="Location of most hydraulically disadvantaged hydrant / ... sprinkler",
    )
    flow_orifice_size: str | None = Field(default=None, description="Flow orifice size")


class SprinklerRow(Record):
    """One row of the Sprinkler Flow Testing Sheet readings table."""

    inches_hg: int = Field(ge=0, description="Inches of mercury (printed row number)")
    discharge_kpa: Measurement = Field(default_factory=Measurement, description="Discharge KPA")
    pump1_discharge_kpa: Measurement = Field(
        default_factory=Measurement, description="Pump 1 discharge KPA"
    )
    pump1_suction_kpa: Measurement = Field(
        default_factory=Measurement, description="Pump 1 suction KPA"
    )
    pump2_discharge_kpa: Measurement = Field(
        default_factory=Measurement, description="Pump 2 discharge KPA"
    )
    pump2_suction_kpa: Measurement = Field(
        default_factory=Measurement, description="Pump 2 suction KPA"
    )
    engine_temp: Measurement = Field(default_factory=Measurement, description="Engine temp")
    oil_pressure_kpa: Measurement = Field(
        default_factory=Measurement, description="Oil pressure KPA"
    )
    rpm: Measurement = Field(default_factory=Measurement, description="RPM's")
    flow_rate_on_form: Measurement = Field(
        default_factory=Measurement, description="Flow rate L/M, as written on the form"
    )
    flow_l_per_min: Measurement = Field(
        default_factory=Measurement, description="Flow calculated from inches of mercury"
    )


class FlowTest(Record):
    """One flow test form, normalised. Keyed by (job_number, kind)."""

    job_number: str | None = Field(default=None, description="Job number / Job #")
    kind: FormKind
    template: Template
    test_date: date | None = Field(default=None, description="Date")
    site: str | None = Field(default=None, description="Site / address")
    testers: tuple[str, ...] = Field(default=(), description="Name of tester")
    duty: FlowAtPressure = Field(
        default_factory=FlowAtPressure,
        description="System duty requirements (as per block plan) / Duty requirements (L/M @ KPA)",
    )
    report: ReportReadings | None = None
    sprinkler_rows: tuple[SprinklerRow, ...] = ()
    annubar_mm: int | None = Field(default=None, description="Annubar size")
    probe: str | None = Field(default=None, description="Probe")
    pumps: bool | None = Field(default=None, description="Pumps")
    photos: tuple[Photo, ...] = ()
    unlabelled_entries: tuple[str, ...] = ()
    provenance: Provenance

    @model_validator(mode="after")
    def _template_shape(self) -> Self:
        if self.template.kind is not self.kind:
            raise ValueError(f"template {self.template} is not a {self.kind} form")
        if self.template.has_report_readings:
            if self.report is None:
                raise ValueError(f"{self.template} needs report readings")
            if self.sprinkler_rows:
                raise ValueError(f"{self.template} has no readings rows")
        elif self.report is not None:
            raise ValueError(f"{self.template} has no report readings")
        return self
