"""D. Step 23 completeness check: rules are data, flags only, Ian decides."""

import hashlib
import re
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path

import pytest

from hsft.blur import blur_score
from hsft.checks import (
    PROPOSED_UNCONFIRMED,
    BlurRule,
    CheckResult,
    CompletenessSuggestion,
    FlowingNotAboveStaticRule,
    MinPhotosRule,
    NonNegativeRule,
    OutcomeStatus,
    PhotoSubjectRule,
    RangeRule,
    ReadableRule,
    RequiredRule,
    RuleSet,
    check_completeness,
    load_rules,
)
from hsft.models import (
    Flag,
    FlowAtPressure,
    FlowTest,
    FormKind,
    Measurement,
    Photo,
    Provenance,
    ReportReadings,
    Severity,
    SprinklerRow,
    Template,
)
from hsft.parsing import parse_flow_at_pressure
from hsft.photo_subject import StubSubjectChecker, SubjectCheck, SubjectStatus
from hsft.units import PRESSURE_UNIT
from tests._images import blurred_png, noise_png
from tests._scan import REPO_ROOT

PROVENANCE = Provenance(adapter="test", message_id=None, sha256="0" * 64, ref=None)
SHARP = noise_png(1)
BLURRED = blurred_png(1)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


IMAGES = {sha(SHARP): SHARP, sha(BLURRED): BLURRED}


@pytest.fixture(scope="module")
def hydrant_rules() -> RuleSet:
    return load_rules(REPO_ROOT / "rules" / "hydrant.toml")


@pytest.fixture(scope="module")
def sprinkler_rules() -> RuleSet:
    return load_rules(REPO_ROOT / "rules" / "sprinkler.toml")


def kpa(value: int | str) -> Measurement:
    return Measurement(value=Decimal(value), unit=PRESSURE_UNIT, raw=f"{value} kPa")


def flow_at_pressure(text: str) -> FlowAtPressure:
    parsed, flags = parse_flow_at_pressure(text, field="test")
    assert flags == ()
    return parsed


def readings(**changes: object) -> ReportReadings:
    values: dict[str, object] = {
        "static_pressure": kpa(600),
        "flowing_pressure": kpa(400),
        "result": flow_at_pressure("10 L/s @ 400 kPa"),
        "towns_mains_pressure": kpa(450),
        "with_pump": False,
        "count_on_site": "2",
        "elevation_of_highest": "3 m",
        "most_disadvantaged_location": "north stair",
        "flow_orifice_size": "25mm",
    }
    values.update(changes)
    return ReportReadings.model_validate(values)


def photos(*images: bytes) -> tuple[Photo, ...]:
    return tuple(Photo(index=index, sha256=sha(image)) for index, image in enumerate(images))


def hydrant(**changes: object) -> FlowTest:
    values: dict[str, object] = {
        "job_number": "900001",
        "kind": FormKind.HYDRANT,
        "template": Template.HYDRANT_REPORT,
        "test_date": "2026-12-01",
        "site": "1 Example Street, Testville",
        "testers": ("Tester A",),
        "duty": flow_at_pressure("9 L/s @ 250 kPa"),
        "report": readings(),
        "photos": photos(SHARP, SHARP),
        "provenance": PROVENANCE,
    }
    values.update(changes)
    return FlowTest.model_validate(values)


def sheet(**changes: object) -> FlowTest:
    values: dict[str, object] = {
        "job_number": "900002",
        "kind": FormKind.SPRINKLER,
        "template": Template.SPRINKLER_SHEET,
        "test_date": "2026-12-01",
        "site": None,
        "duty": flow_at_pressure("500 L/M @ 300 KPA"),
        "annubar_mm": 50,
        "pumps": False,
        "sprinkler_rows": (
            SprinklerRow(inches_hg=1, discharge_kpa=kpa(700)),
            SprinklerRow(inches_hg=2, discharge_kpa=kpa(680)),
        ),
        "provenance": PROVENANCE,
    }
    values.update(changes)
    return FlowTest.model_validate(values)


def run(test: FlowTest, rules: RuleSet, images: Mapping[str, bytes] = IMAGES) -> CheckResult:
    return check_completeness(test, rules, images, StubSubjectChecker())


def by_code(result: CheckResult, code: str) -> list[Flag]:
    return [flag for flag in result.flags if flag.code == code]


# --- Rule files ---------------------------------------------------------------------------------


def test_rule_files_ship_unconfirmed_with_unique_ids(
    hydrant_rules: RuleSet, sprinkler_rules: RuleSet
) -> None:
    all_rules = [*hydrant_rules.rules, *sprinkler_rules.rules]
    assert all(rule.status == PROPOSED_UNCONFIRMED for rule in all_rules)
    ids = [rule.id for rule in all_rules]
    assert len(ids) == len(set(ids))


def test_unknown_field_in_rules_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "rules.toml"
    path.write_text(
        'form = "hydrant"\ntemplates = ["HYDRANT_REPORT"]\n[[rules]]\nid = "x"\n'
        'kind = "required"\nfield = "report.colour"\nlabel = "x"\nseverity = "BLOCKING"\n'
        'status = "PROPOSED_UNCONFIRMED"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match=r"report\.colour"):
        load_rules(path)


RANGE_RULE = (
    'form = "hydrant"\ntemplates = ["HYDRANT_REPORT"]\n[[rules]]\nid = "x"\nkind = "range"\n'
    'field = "report.static_pressure"\nlabel = "x"\nseverity = "ADVISORY"\n'
    'status = "PROPOSED_UNCONFIRMED"\n'
)


def test_range_bounds_load_as_min_value_and_max_value(tmp_path: Path) -> None:
    path = tmp_path / "rules.toml"
    path.write_text(RANGE_RULE + "min_value = 100\nmax_value = 900\n", encoding="utf-8")
    (rule,) = load_rules(path).rules
    assert isinstance(rule, RangeRule)
    assert (rule.min_value, rule.max_value) == (Decimal(100), Decimal(900))


def test_unknown_range_bound_key_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "rules.toml"
    path.write_text(RANGE_RULE + "min_kpa = 100\n", encoding="utf-8")
    with pytest.raises(ValueError, match="min_kpa"):
        load_rules(path)


RULE_MODELS = (
    RequiredRule,
    ReadableRule,
    NonNegativeRule,
    RangeRule,
    FlowingNotAboveStaticRule,
    MinPhotosRule,
    BlurRule,
    PhotoSubjectRule,
)


@pytest.mark.parametrize("name", ["hydrant.toml", "sprinkler.toml"])
def test_rule_file_comments_name_real_keys(name: str) -> None:
    known = {key for model in RULE_MODELS for key in model.model_fields}
    comments = [
        line
        for line in (REPO_ROOT / "rules" / name).read_text(encoding="utf-8").splitlines()
        if line.lstrip().startswith("#")
    ]
    named = {
        key
        for line in comments
        for match in re.finditer(r"\bAdd (\w+)(?: and/or (\w+))?", line)
        for key in match.groups()
        if key
    }
    assert named <= known, f"{name} comments name unknown keys: {sorted(named - known)}"


def test_rules_for_another_kind_are_refused(sprinkler_rules: RuleSet) -> None:
    with pytest.raises(ValueError, match="hydrant"):
        run(hydrant(), sprinkler_rules)


# --- Hydrant report -----------------------------------------------------------------------------


def test_complete_form_suggests_complete(hydrant_rules: RuleSet) -> None:
    result = run(hydrant(), hydrant_rules)
    assert result.suggestion is CompletenessSuggestion.SUGGEST_COMPLETE
    assert not [flag for flag in result.flags if flag.severity is Severity.BLOCKING]


@pytest.mark.parametrize(
    ("changes", "field", "severity"),
    [
        ({"job_number": None}, "job_number", Severity.BLOCKING),
        ({"test_date": None}, "test_date", Severity.BLOCKING),
        ({"site": None}, "site", Severity.BLOCKING),
        ({"duty": FlowAtPressure()}, "duty", Severity.BLOCKING),
        ({"report": readings(result=FlowAtPressure())}, "report.result", Severity.BLOCKING),
        (
            {"report": readings(static_pressure=Measurement())},
            "report.static_pressure",
            Severity.BLOCKING,
        ),
        ({"testers": ()}, "testers", Severity.ADVISORY),
        (
            {"report": readings(flow_orifice_size=None)},
            "report.flow_orifice_size",
            Severity.ADVISORY,
        ),
    ],
)
def test_blank_required_field_is_flagged(
    hydrant_rules: RuleSet, changes: dict[str, object], field: str, severity: Severity
) -> None:
    result = run(hydrant(**changes), hydrant_rules)
    [flag] = [flag for flag in by_code(result, "REQUIRED_BLANK") if flag.field == field]
    assert flag.severity is severity
    assert flag.observed == "(blank)"
    assert flag.rule_id


def test_blocking_blank_suggests_incomplete(hydrant_rules: RuleSet) -> None:
    result = run(hydrant(job_number=None), hydrant_rules)
    assert result.suggestion is CompletenessSuggestion.SUGGEST_INCOMPLETE


def test_unreadable_value_keeps_raw_text(hydrant_rules: RuleSet) -> None:
    result = run(hydrant(report=readings(static_pressure=Measurement(raw="high"))), hydrant_rules)
    [flag] = by_code(result, "UNREADABLE_VALUE")
    assert (flag.field, flag.observed, flag.severity) == (
        "report.static_pressure",
        "high",
        Severity.BLOCKING,
    )
    assert not by_code(result, "REQUIRED_BLANK")


def test_negative_value_is_flagged(hydrant_rules: RuleSet) -> None:
    result = run(hydrant(report=readings(towns_mains_pressure=kpa(-5))), hydrant_rules)
    [flag] = by_code(result, "NEGATIVE_VALUE")
    assert (flag.field, flag.observed) == ("report.towns_mains_pressure", "-5")


def test_flowing_above_static_is_flagged(hydrant_rules: RuleSet) -> None:
    result = run(hydrant(report=readings(flowing_pressure=kpa(650))), hydrant_rules)
    [flag] = by_code(result, "FLOWING_ABOVE_STATIC")
    assert flag.severity is Severity.BLOCKING
    assert flag.observed == "static 600 kPa, flowing 650 kPa"


def test_flowing_above_static_is_allowed_with_pump(hydrant_rules: RuleSet) -> None:
    result = run(hydrant(report=readings(flowing_pressure=kpa(650), with_pump=True)), hydrant_rules)
    assert not by_code(result, "FLOWING_ABOVE_STATIC")


def test_null_thresholds_report_observed_values(hydrant_rules: RuleSet) -> None:
    result = run(hydrant(photos=photos(SHARP, BLURRED)), hydrant_rules)
    unset = {flag.field: flag for flag in by_code(result, "THRESHOLD_NOT_SET")}
    assert unset["photos"].observed is not None
    count_flag = next(
        flag for flag in by_code(result, "THRESHOLD_NOT_SET") if flag.observed == "2 photos"
    )
    assert count_flag.severity is Severity.ADVISORY
    scores = [
        flag for flag in by_code(result, "THRESHOLD_NOT_SET") if "photo 0:" in (flag.observed or "")
    ]
    assert len(scores) == 1
    assert f"{blur_score(SHARP):.1f}" in (scores[0].observed or "")
    assert "report.static_pressure" in unset


def test_photo_subject_is_unchecked_by_default(hydrant_rules: RuleSet) -> None:
    result = run(hydrant(), hydrant_rules)
    [flag] = by_code(result, "PHOTO_SUBJECT_UNCHECKED")
    assert flag.severity is Severity.INFO
    assert "Gemini check disabled" in flag.message
    assert {photo.subject for photo in result.photos} == {SubjectStatus.UNCHECKED}


def test_missing_image_bytes_are_flagged(hydrant_rules: RuleSet) -> None:
    result = run(hydrant(), hydrant_rules, images={})
    assert by_code(result, "PHOTO_UNAVAILABLE")


def test_every_flag_names_field_rule_and_observed_value(hydrant_rules: RuleSet) -> None:
    broken = hydrant(
        job_number=None,
        testers=(),
        report=readings(
            static_pressure=Measurement(raw="high"),
            flowing_pressure=kpa(650),
            result=FlowAtPressure(),
        ),
        photos=photos(SHARP, BLURRED),
    )
    result = run(broken, hydrant_rules, images={sha(SHARP): SHARP})
    assert result.flags
    for flag in result.flags:
        assert flag.field is not None
        assert flag.rule_id is not None
        assert flag.observed is not None


def range_rules(tmp_path: Path, bounds: str) -> RuleSet:
    path = tmp_path / "range.toml"
    path.write_text(RANGE_RULE + bounds, encoding="utf-8")
    return load_rules(path)


def static_flags(result: CheckResult, code: str) -> list[Flag]:
    return [flag for flag in by_code(result, code) if flag.field == "report.static_pressure"]


@pytest.mark.parametrize(
    ("bounds", "unset"),
    [("min_value = 100\n", "maximum"), ("max_value = 900\n", "minimum")],
)
def test_one_sided_range_reports_the_unset_bound(tmp_path: Path, bounds: str, unset: str) -> None:
    result = run(hydrant(), range_rules(tmp_path, bounds))
    (flag,) = static_flags(result, "THRESHOLD_NOT_SET")
    assert f"no {unset} set yet" in flag.message
    assert flag.observed == "600 kPa"
    assert not static_flags(result, "OUT_OF_RANGE")


@pytest.mark.parametrize(
    ("bounds", "unset"),
    [("min_value = 700\n", "maximum"), ("max_value = 500\n", "minimum")],
)
def test_one_sided_range_outside_the_set_bound_reports_both(
    tmp_path: Path, bounds: str, unset: str
) -> None:
    result = run(hydrant(), range_rules(tmp_path, bounds))
    assert len(static_flags(result, "OUT_OF_RANGE")) == 1
    (flag,) = static_flags(result, "THRESHOLD_NOT_SET")
    assert f"no {unset} set yet" in flag.message


def test_range_with_no_bounds_reports_one_threshold_not_set(tmp_path: Path) -> None:
    result = run(hydrant(), range_rules(tmp_path, ""))
    (flag,) = static_flags(result, "THRESHOLD_NOT_SET")
    assert "no threshold set yet" in flag.message
    assert not static_flags(result, "OUT_OF_RANGE")


def test_range_with_both_bounds_reports_no_threshold_not_set(tmp_path: Path) -> None:
    result = run(hydrant(), range_rules(tmp_path, "min_value = 100\nmax_value = 900\n"))
    assert not static_flags(result, "THRESHOLD_NOT_SET")
    assert not static_flags(result, "OUT_OF_RANGE")


# --- Sprinkler ----------------------------------------------------------------------------------


def test_sprinkler_sheet_photo_rules_are_not_applicable(sprinkler_rules: RuleSet) -> None:
    result = run(sheet(), sprinkler_rules)
    photo_rules = {rule.id for rule in sprinkler_rules.rules if rule.field == "photos"}
    assert photo_rules
    outcomes = {outcome.rule_id: outcome.status for outcome in result.outcomes}
    assert {outcomes[rule_id] for rule_id in photo_rules} == {OutcomeStatus.NOT_APPLICABLE}
    assert not [flag for flag in result.flags if flag.field == "photos"]
    assert result.suggestion is CompletenessSuggestion.SUGGEST_COMPLETE


def test_sprinkler_sheet_needs_readings_annubar_and_pumps(sprinkler_rules: RuleSet) -> None:
    result = run(sheet(sprinkler_rows=(), annubar_mm=None, pumps=None), sprinkler_rules)
    blank = {flag.field for flag in by_code(result, "REQUIRED_BLANK")}
    assert {"sprinkler_rows", "annubar_mm", "pumps"} <= blank
    assert result.suggestion is CompletenessSuggestion.SUGGEST_INCOMPLETE


def test_sprinkler_sheet_blank_site_is_advisory(sprinkler_rules: RuleSet) -> None:
    [flag] = [flag for flag in by_code(run(sheet(), sprinkler_rules), "REQUIRED_BLANK")]
    assert (flag.field, flag.severity) == ("site", Severity.ADVISORY)


def test_unreadable_reading_names_its_row(sprinkler_rules: RuleSet) -> None:
    rows = (
        SprinklerRow(inches_hg=1, discharge_kpa=kpa(700)),
        SprinklerRow(inches_hg=2, discharge_kpa=Measurement(raw="7OO")),
    )
    [flag] = by_code(run(sheet(sprinkler_rows=rows), sprinkler_rules), "UNREADABLE_VALUE")
    assert (flag.field, flag.observed) == ("sprinkler_rows[inches_hg=2].discharge_kpa", "7OO")


def test_negative_suction_is_allowed(sprinkler_rules: RuleSet) -> None:
    rows = (SprinklerRow(inches_hg=1, discharge_kpa=kpa(700), pump1_suction_kpa=kpa(-20)),)
    assert not by_code(run(sheet(sprinkler_rows=rows), sprinkler_rules), "NEGATIVE_VALUE")


def test_sprinkler_test_report_uses_photo_rules(sprinkler_rules: RuleSet) -> None:
    report_form = hydrant(
        kind=FormKind.SPRINKLER, template=Template.SPRINKLER_TEST, photos=photos(SHARP)
    )
    result = run(report_form, sprinkler_rules)
    assert any(flag.field == "photos" for flag in result.flags)


# --- Thresholds once Ian sets them --------------------------------------------------------------


class RecordingChecker:
    def __init__(self, status: SubjectStatus = SubjectStatus.OK) -> None:
        self.seen: list[bytes] = []
        self.status = status

    def check(self, image: bytes, expected_subject: str | None) -> SubjectCheck:
        self.seen.append(image)
        return SubjectCheck(status=self.status, reason="test checker")


def photo_rules(tmp_path: Path, min_photos: int, min_score: float) -> RuleSet:
    path = tmp_path / "photos.toml"
    path.write_text(
        f"""
form = "hydrant"
templates = ["HYDRANT_REPORT"]

[[rules]]
id = "t.photos.count"
kind = "min_photos"
label = "Photos"
severity = "BLOCKING"
status = "PROPOSED_UNCONFIRMED"
min = {min_photos}

[[rules]]
id = "t.photos.blur"
kind = "blur"
label = "Photos"
severity = "BLOCKING"
status = "PROPOSED_UNCONFIRMED"
min_score = {min_score}

[[rules]]
id = "t.photos.subject"
kind = "photo_subject"
label = "Photos"
severity = "ADVISORY"
status = "PROPOSED_UNCONFIRMED"
expected_subject = "a pressure gauge"
""",
        encoding="utf-8",
    )
    return load_rules(path)


def test_thresholds_flag_too_few_and_blurry_photos(tmp_path: Path) -> None:
    midpoint = (blur_score(SHARP) + blur_score(BLURRED)) / 2
    rules = photo_rules(tmp_path, min_photos=3, min_score=midpoint)
    checker = RecordingChecker()
    result = check_completeness(hydrant(photos=photos(SHARP, BLURRED)), rules, IMAGES, checker)
    [few] = by_code(result, "TOO_FEW_PHOTOS")
    assert (few.observed, few.severity) == ("2 photos", Severity.BLOCKING)
    [blurry] = by_code(result, "PHOTO_BLURRY")
    assert blurry.field == "photos[1]"
    assert checker.seen == [SHARP]
    assert result.suggestion is CompletenessSuggestion.SUGGEST_INCOMPLETE


def test_flagged_subject_is_advisory(tmp_path: Path) -> None:
    rules = photo_rules(tmp_path, min_photos=1, min_score=0.0)
    checker = RecordingChecker(SubjectStatus.FLAGGED)
    result = check_completeness(hydrant(photos=photos(SHARP)), rules, IMAGES, checker)
    [flag] = by_code(result, "PHOTO_SUBJECT")
    assert (flag.severity, flag.field) == (Severity.ADVISORY, "photos[0]")
    assert "test checker" in flag.message
    assert result.suggestion is CompletenessSuggestion.SUGGEST_COMPLETE


def test_stub_checker_never_checks() -> None:
    assert StubSubjectChecker().check(SHARP, "a pressure gauge") == SubjectCheck(
        status=SubjectStatus.UNCHECKED, reason="Gemini check disabled"
    )
