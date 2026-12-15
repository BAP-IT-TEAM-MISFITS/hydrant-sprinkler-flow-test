"""Step 23 completeness check. Rules are data (rules/*.toml); the check only flags. Ian decides."""

import tomllib
from collections.abc import Iterator, Mapping, Sequence
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Final, Literal, Self

from pydantic import Field, ValidationError, field_validator, model_validator

from hsft.blur import UnreadableImageError, blur_score
from hsft.models import (
    Flag,
    FlowAtPressure,
    FlowTest,
    FormKind,
    Measurement,
    Photo,
    Record,
    Severity,
    SprinklerRow,
    Template,
)
from hsft.photo_subject import PhotoSubjectChecker, SubjectCheck, SubjectStatus

PROPOSED_UNCONFIRMED = "PROPOSED_UNCONFIRMED"

REQUIRED_BLANK = "REQUIRED_BLANK"
UNREADABLE_VALUE = "UNREADABLE_VALUE"
NEGATIVE_VALUE = "NEGATIVE_VALUE"
OUT_OF_RANGE = "OUT_OF_RANGE"
THRESHOLD_NOT_SET = "THRESHOLD_NOT_SET"
FLOWING_ABOVE_STATIC = "FLOWING_ABOVE_STATIC"
TOO_FEW_PHOTOS = "TOO_FEW_PHOTOS"
PHOTO_BLURRY = "PHOTO_BLURRY"
PHOTO_UNREADABLE = "PHOTO_UNREADABLE"
PHOTO_UNAVAILABLE = "PHOTO_UNAVAILABLE"
PHOTO_SUBJECT = "PHOTO_SUBJECT"
PHOTO_SUBJECT_UNCHECKED = "PHOTO_SUBJECT_UNCHECKED"

BLANK = "(blank)"
PHOTOS: Final = "photos"
ROWS = "sprinkler_rows"

ROW_COLUMNS = (
    "discharge_kpa",
    "pump1_discharge_kpa",
    "pump1_suction_kpa",
    "pump2_discharge_kpa",
    "pump2_suction_kpa",
    "engine_temp",
    "oil_pressure_kpa",
    "rpm",
    "flow_rate_on_form",
)
# Fields holding a value or a "flow @ pressure" entry: these can be read, signed and ranged.
VALUE_FIELDS = frozenset(
    {
        "duty",
        "report.static_pressure",
        "report.flowing_pressure",
        "report.result",
        "report.towns_mains_pressure",
        *(f"{ROWS}.{column}" for column in ROW_COLUMNS),
    }
)
FIELDS = VALUE_FIELDS | {
    "job_number",
    "test_date",
    "site",
    "testers",
    "annubar_mm",
    "pumps",
    ROWS,
    "report.count_on_site",
    "report.elevation_of_highest",
    "report.most_disadvantaged_location",
    "report.flow_orifice_size",
}

RuleStatus = Literal["PROPOSED_UNCONFIRMED", "CONFIRMED"]


# --- Rule definitions ---------------------------------------------------------------------------


class _Rule(Record):
    id: str
    label: str
    severity: Literal[Severity.BLOCKING, Severity.ADVISORY]
    status: RuleStatus
    templates: tuple[Template, ...] | None = None


class _FieldRule(_Rule):
    field: str

    @field_validator("field")
    @classmethod
    def _known_field(cls, value: str) -> str:
        if value not in FIELDS:
            raise ValueError(f"unknown field {value!r}")
        return value


class _ValueRule(_FieldRule):
    @field_validator("field")
    @classmethod
    def _value_field(cls, value: str) -> str:
        if value not in VALUE_FIELDS:
            raise ValueError(f"field {value!r} does not hold a value")
        return value


class RequiredRule(_FieldRule):
    kind: Literal["required"]


class ReadableRule(_ValueRule):
    kind: Literal["readable"]


class NonNegativeRule(_ValueRule):
    kind: Literal["non_negative"]


class RangeRule(_ValueRule):
    """Bounds in the field's canonical unit (kPa or L/min). Unset until Ian gives them."""

    kind: Literal["range"]
    min_value: Decimal | None = None
    max_value: Decimal | None = None


class FlowingNotAboveStaticRule(_FieldRule):
    kind: Literal["flowing_not_above_static"]


class MinPhotosRule(_Rule):
    kind: Literal["min_photos"]
    field: Literal["photos"] = PHOTOS
    min: int | None = Field(default=None, ge=0)


class BlurRule(_Rule):
    kind: Literal["blur"]
    field: Literal["photos"] = PHOTOS
    min_score: float | None = Field(default=None, ge=0)


class PhotoSubjectRule(_Rule):
    kind: Literal["photo_subject"]
    field: Literal["photos"] = PHOTOS
    expected_subject: str | None = None


Rule = Annotated[
    RequiredRule
    | ReadableRule
    | NonNegativeRule
    | RangeRule
    | FlowingNotAboveStaticRule
    | MinPhotosRule
    | BlurRule
    | PhotoSubjectRule,
    Field(discriminator="kind"),
]


class RuleSet(Record):
    form: FormKind
    templates: tuple[Template, ...]
    rules: tuple[Rule, ...]

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if any(template.kind is not self.form for template in self.templates):
            raise ValueError(f"templates must all be {self.form} templates")
        ids = [rule.id for rule in self.rules]
        if len(ids) != len(set(ids)):
            raise ValueError("rule ids must be unique")
        for rule in self.rules:
            if rule.templates and not set(rule.templates) <= set(self.templates):
                raise ValueError(f"rule {rule.id} names a template outside this file")
        return self

    def templates_for(self, rule: Rule) -> tuple[Template, ...]:
        return rule.templates or self.templates


def load_rules(path: Path) -> RuleSet:
    """Read and validate a rules file."""
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    try:
        return RuleSet.model_validate(data)
    except ValidationError as error:
        raise ValueError(f"invalid rules in {path}: {error}") from error


# --- Results ------------------------------------------------------------------------------------


class CompletenessSuggestion(StrEnum):
    SUGGEST_COMPLETE = "SUGGEST_COMPLETE"
    SUGGEST_INCOMPLETE = "SUGGEST_INCOMPLETE"


class OutcomeStatus(StrEnum):
    OK = "OK"
    FLAGGED = "FLAGGED"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class RuleOutcome(Record):
    rule_id: str
    status: OutcomeStatus


class PhotoCheck(Record):
    index: int
    sha256: str
    blur_score: float | None
    subject: SubjectStatus
    subject_reason: str | None


class CheckResult(Record):
    """Advice for Ian. The decision is recorded only when Ian's approval is recorded."""

    template: Template
    suggestion: CompletenessSuggestion
    flags: tuple[Flag, ...]
    outcomes: tuple[RuleOutcome, ...]
    photos: tuple[PhotoCheck, ...]


# --- Field access -------------------------------------------------------------------------------


def _value(test: FlowTest, path: str) -> object:
    if path.startswith("report."):
        return None if test.report is None else getattr(test.report, path.removeprefix("report."))
    return getattr(test, path)


def _row_has_reading(row: SprinklerRow) -> bool:
    return any(not getattr(row, column).is_blank for column in ROW_COLUMNS)


def _is_blank(test: FlowTest, path: str) -> bool:
    if path == ROWS:
        return not any(_row_has_reading(row) for row in test.sprinkler_rows)
    value = _value(test, path)
    if value is None:
        return True
    if isinstance(value, Measurement | FlowAtPressure):
        return value.is_blank
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, tuple):
        return not any(isinstance(item, str) and item.strip() for item in value)
    return False


def _values(test: FlowTest, path: str) -> Iterator[tuple[str, Measurement | FlowAtPressure]]:
    """(field name, value) pairs; one per readings row for sprinkler_rows columns."""
    if path.startswith(f"{ROWS}."):
        column = path.removeprefix(f"{ROWS}.")
        for row in test.sprinkler_rows:
            yield f"{ROWS}[inches_hg={row.inches_hg}].{column}", getattr(row, column)
        return
    value = _value(test, path)
    if isinstance(value, Measurement | FlowAtPressure):
        yield path, value


def _measurements(value: Measurement | FlowAtPressure) -> tuple[Measurement, ...]:
    return (value,) if isinstance(value, Measurement) else (value.flow, value.pressure)


def _number(value: Decimal) -> str:
    return format(value, "f")


def _flag(rule: Rule, code: str, field: str, observed: str, message: str) -> Flag:
    return Flag(
        code=code,
        severity=rule.severity,
        field=field,
        rule_id=rule.id,
        observed=observed,
        message=f"{rule.label}: {message}",
    )


def _threshold_not_set(rule: Rule, field: str, observed: str, bound: str = "threshold") -> Flag:
    return Flag(
        code=THRESHOLD_NOT_SET,
        severity=Severity.ADVISORY,
        field=field,
        rule_id=rule.id,
        observed=observed,
        message=f"{rule.label}: no {bound} set yet, so this is reported, not passed",
    )


# --- Field rules --------------------------------------------------------------------------------


def _required(rule: RequiredRule, test: FlowTest) -> list[Flag]:
    if not _is_blank(test, rule.field):
        return []
    return [_flag(rule, REQUIRED_BLANK, rule.field, BLANK, "required field is blank")]


def _readable(rule: ReadableRule, test: FlowTest) -> list[Flag]:
    flags = []
    for field, value in _values(test, rule.field):
        if not value.is_blank and any(part.value is None for part in _measurements(value)):
            raw = value.raw or ""
            flags.append(_flag(rule, UNREADABLE_VALUE, field, raw, "value could not be read"))
    return flags


def _non_negative(rule: NonNegativeRule, test: FlowTest) -> list[Flag]:
    flags = []
    for field, value in _values(test, rule.field):
        for part in _measurements(value):
            if part.value is not None and part.value < 0:
                flags.append(
                    _flag(rule, NEGATIVE_VALUE, field, _number(part.value), "value is below zero")
                )
    return flags


def _in_range(rule: RangeRule, test: FlowTest) -> list[Flag]:
    flags = []
    for field, value in _values(test, rule.field):
        for part in _measurements(value):
            if part.value is None:
                continue
            observed = f"{_number(part.value)} {part.unit or ''}".strip()
            if rule.min_value is None and rule.max_value is None:
                flags.append(_threshold_not_set(rule, field, observed))
                continue
            if (rule.min_value is not None and part.value < rule.min_value) or (
                rule.max_value is not None and part.value > rule.max_value
            ):
                flags.append(_flag(rule, OUT_OF_RANGE, field, observed, "value is out of range"))
            if rule.min_value is None:
                flags.append(_threshold_not_set(rule, field, observed, "minimum"))
            elif rule.max_value is None:
                flags.append(_threshold_not_set(rule, field, observed, "maximum"))
    return flags


def _flowing_not_above_static(rule: FlowingNotAboveStaticRule, test: FlowTest) -> list[Flag]:
    report = test.report
    if report is None or report.with_pump:
        return []
    static, flowing = report.static_pressure.value, report.flowing_pressure.value
    if static is None or flowing is None or flowing <= static:
        return []
    observed = f"static {_number(static)} kPa, flowing {_number(flowing)} kPa"
    message = "flowing pressure is above static pressure and the form does not say 'with pump'"
    return [_flag(rule, FLOWING_ABOVE_STATIC, rule.field, observed, message)]


# --- Photo rules --------------------------------------------------------------------------------


class _Photos:
    """Photo bytes, blur scores and subject results shared by the photo rules of one check."""

    def __init__(self, photos: Sequence[Photo], images: Mapping[str, bytes]) -> None:
        self.photos = photos
        self.images = images
        self.scores: dict[int, float | None] = {}
        self.blurry: set[int] = set()
        self.subjects: dict[int, SubjectCheck] = {}
        self.used = False

    def score(self, photo: Photo) -> float | None:
        """Blur score, or None when the bytes are missing or unreadable."""
        if photo.index not in self.scores:
            data = self.images.get(photo.sha256)
            try:
                self.scores[photo.index] = None if data is None else blur_score(data)
            except UnreadableImageError:
                self.scores[photo.index] = None
        return self.scores[photo.index]

    def results(self) -> tuple[PhotoCheck, ...]:
        if not self.used:
            return ()
        unchecked = SubjectCheck(status=SubjectStatus.UNCHECKED, reason="not checked")
        return tuple(
            PhotoCheck(
                index=photo.index,
                sha256=photo.sha256,
                blur_score=self.score(photo),
                subject=self.subjects.get(photo.index, unchecked).status,
                subject_reason=self.subjects.get(photo.index, unchecked).reason,
            )
            for photo in self.photos
        )


def _photo_field(photo: Photo) -> str:
    return f"{PHOTOS}[{photo.index}]"


def _min_photos(rule: MinPhotosRule, test: FlowTest) -> list[Flag]:
    observed = f"{len(test.photos)} photos"
    if rule.min is None:
        return [_threshold_not_set(rule, PHOTOS, observed)]
    if len(test.photos) < rule.min:
        return [_flag(rule, TOO_FEW_PHOTOS, PHOTOS, observed, f"fewer than {rule.min} photos")]
    return []


def _blur(rule: BlurRule, photos: _Photos) -> list[Flag]:
    flags: list[Flag] = []
    scored: list[tuple[Photo, float]] = []
    for photo in photos.photos:
        score = photos.score(photo)
        if photo.sha256 not in photos.images:
            flags.append(
                Flag(
                    code=PHOTO_UNAVAILABLE,
                    severity=Severity.ADVISORY,
                    field=_photo_field(photo),
                    rule_id=rule.id,
                    observed="no image bytes",
                    message=f"{rule.label}: the photo was not available to check",
                )
            )
        elif score is None:
            flags.append(
                _flag(rule, PHOTO_UNREADABLE, _photo_field(photo), "unreadable", "photo unreadable")
            )
        else:
            scored.append((photo, score))
    if rule.min_score is None:
        listed = "; ".join(f"photo {photo.index}: {score:.1f}" for photo, score in scored)
        return [*flags, _threshold_not_set(rule, PHOTOS, listed or "no scored photos")]
    for photo, score in scored:
        if score < rule.min_score:
            photos.blurry.add(photo.index)
            flags.append(
                _flag(rule, PHOTO_BLURRY, _photo_field(photo), f"{score:.1f}", "photo looks blurry")
            )
    return flags


def _photo_subject(
    rule: PhotoSubjectRule, photos: _Photos, checker: PhotoSubjectChecker
) -> list[Flag]:
    flags: list[Flag] = []
    unchecked: list[SubjectCheck] = []
    for photo in photos.photos:
        data = photos.images.get(photo.sha256)
        if data is None or photos.score(photo) is None or photo.index in photos.blurry:
            continue
        result = checker.check(data, rule.expected_subject)
        photos.subjects[photo.index] = result
        if result.status is SubjectStatus.FLAGGED:
            flags.append(_flag(rule, PHOTO_SUBJECT, _photo_field(photo), "flagged", result.reason))
        elif result.status is SubjectStatus.UNCHECKED:
            unchecked.append(result)
    if unchecked:
        flags.append(
            Flag(
                code=PHOTO_SUBJECT_UNCHECKED,
                severity=Severity.INFO,
                field=PHOTOS,
                rule_id=rule.id,
                observed=f"{len(unchecked)} photos unchecked",
                message=f"{rule.label}: subject not checked ({unchecked[0].reason})",
            )
        )
    return flags


# --- Engine -------------------------------------------------------------------------------------


def _evaluate(
    rule: Rule, test: FlowTest, photos: _Photos, checker: PhotoSubjectChecker
) -> list[Flag]:
    match rule:
        case RequiredRule():
            return _required(rule, test)
        case ReadableRule():
            return _readable(rule, test)
        case NonNegativeRule():
            return _non_negative(rule, test)
        case RangeRule():
            return _in_range(rule, test)
        case FlowingNotAboveStaticRule():
            return _flowing_not_above_static(rule, test)
        case MinPhotosRule():
            photos.used = True
            return _min_photos(rule, test)
        case BlurRule():
            photos.used = True
            return _blur(rule, photos)
        case PhotoSubjectRule():
            photos.used = True
            return _photo_subject(rule, photos, checker)


def check_completeness(
    test: FlowTest,
    rules: RuleSet,
    images: Mapping[str, bytes],
    checker: PhotoSubjectChecker,
) -> CheckResult:
    """Run every applicable rule. Photo subject checks run last, on photos not flagged blurry."""
    if test.kind is not rules.form:
        raise ValueError(f"{rules.form} rules cannot check a {test.kind} form")
    photos = _Photos(test.photos, images)
    ordered = sorted(rules.rules, key=lambda rule: isinstance(rule, PhotoSubjectRule))
    flags: list[Flag] = []
    outcomes: list[RuleOutcome] = []
    for rule in ordered:
        if test.template not in rules.templates_for(rule):
            outcomes.append(RuleOutcome(rule_id=rule.id, status=OutcomeStatus.NOT_APPLICABLE))
            continue
        found = _evaluate(rule, test, photos, checker)
        status = OutcomeStatus.FLAGGED if found else OutcomeStatus.OK
        outcomes.append(RuleOutcome(rule_id=rule.id, status=status))
        flags.extend(found)
    blocking = any(flag.severity is Severity.BLOCKING for flag in flags)
    return CheckResult(
        template=test.template,
        suggestion=(
            CompletenessSuggestion.SUGGEST_INCOMPLETE
            if blocking
            else CompletenessSuggestion.SUGGEST_COMPLETE
        ),
        flags=tuple(flags),
        outcomes=tuple(outcomes),
        photos=photos.results(),
    )
