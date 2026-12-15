"""Reading a whole form PDF into a FlowTest. Never guess: unclear values are flags."""

import hashlib
from datetime import date
from decimal import Decimal

import pytest

from hsft.blur import blur_score
from hsft.checks import CompletenessSuggestion, check_completeness, load_rules
from hsft.curves import load_curve_mapping, suggest_for_flow_test
from hsft.extract import (
    TABLE_COLUMN_NOT_FOUND,
    TABLE_NOT_FOUND,
    TABLE_VALUE_OUTSIDE_ROW,
    UNLABELLED_ENTRY,
    Extraction,
    PdfFormExtractor,
)
from hsft.flow import (
    ANNUBAR_FLOW_COEFFICIENTS,
    ANNUBAR_SIZE_MISSING,
    UNSUPPORTED_ANNUBAR_SIZE,
)
from hsft.forms import JOB_FROM_FORM_NAME, LABEL_NOT_FOUND, read_header
from hsft.models import FormKind, Provenance, Severity, Template
from hsft.parsing import UNIT_MISSING
from hsft.pdf_text import read_pdf_photos, read_pdf_text
from hsft.photo_subject import StubSubjectChecker
from hsft.verdict import Suggestion
from tests._fixtures import (
    GOFORMZ_HYDRANT_NAME,
    blank_job_hydrant_pdf,
    filled,
    form_pdf,
    images_pdf,
    pdf_from_rows,
    placed_pdf,
    printed,
)
from tests._scan import REPO_ROOT

SHEET_COLUMNS = [
    "Inches of mercury",
    "Discharge KPA",
    "Pump 1 discharge KPA",
    "Pump 1 suction KPA",
    "Pump 2 discharge KPA",
    "Pump 2 suction KPA",
    "Engine temp",
    "Oil pressure KPA",
    "RPM's",
    "Flow rate L/M",
]


def extract(data: bytes, template: Template) -> Extraction:
    provenance = Provenance(
        adapter="pdf", message_id=None, sha256=hashlib.sha256(data).hexdigest(), ref="form.pdf"
    )
    return PdfFormExtractor().extract(data, template, provenance)


def codes(extraction: Extraction) -> dict[str | None, set[str]]:
    found: dict[str | None, set[str]] = {}
    for flag in extraction.flags:
        found.setdefault(flag.field, set()).add(flag.code)
    return found


@pytest.fixture(scope="module")
def hydrant() -> Extraction:
    return extract(form_pdf("hydrant-900101"), Template.HYDRANT_REPORT)


@pytest.fixture(scope="module")
def sheet() -> Extraction:
    return extract(form_pdf("sprinkler-sheet-900101"), Template.SPRINKLER_SHEET)


@pytest.fixture(scope="module")
def sprinkler_test() -> Extraction:
    return extract(form_pdf("sprinkler-test-900505"), Template.SPRINKLER_TEST)


# --- Hydrant report -----------------------------------------------------------------------------


def test_hydrant_header_and_people(hydrant: Extraction) -> None:
    test = hydrant.test
    assert (test.kind, test.template, test.job_number) == (
        FormKind.HYDRANT,
        Template.HYDRANT_REPORT,
        "900101",
    )
    assert test.site == "12 Example Road, Sampleton"
    assert test.test_date is not None
    assert test.test_date.isoformat() == "2026-12-01"
    assert test.testers == ("Tester A",)
    assert test.provenance.ref == "form.pdf"


def test_hydrant_readings_in_canonical_units(hydrant: Extraction) -> None:
    report = hydrant.test.report
    assert report is not None
    assert hydrant.test.duty.flow.value == Decimal(600)
    assert hydrant.test.duty.pressure.value == Decimal(250)
    assert report.static_pressure.value == Decimal(600)
    assert report.flowing_pressure.value == Decimal(400)
    assert report.towns_mains_pressure.value == Decimal(450)
    assert report.result.flow.value == Decimal(720)
    assert report.result.raw == "12 L/s @ 400 kPa"
    assert (report.count_on_site, report.elevation_of_highest) == ("2", "3 m")
    assert report.most_disadvantaged_location == "North stair"
    assert report.flow_orifice_size == "25mm"
    assert report.with_pump is False


def test_complete_hydrant_form_has_no_flags(hydrant: Extraction) -> None:
    assert hydrant.flags == ()


def test_photos_are_extracted_without_the_logo(hydrant: Extraction) -> None:
    photos = hydrant.test.photos
    assert [photo.index for photo in photos] == [0, 1, 2]
    assert {photo.sha256 for photo in photos} <= set(hydrant.images)
    scores = [blur_score(hydrant.images[photo.sha256]) for photo in photos]
    assert scores[0] > scores[2]
    assert scores[1] > scores[2]


LOGO, BADGE = (37.5, 18.8, 100.0, 90), (462.3, 711.5, 108.0, 91)


def test_images_repeated_on_every_page_are_not_photos() -> None:
    pdf = images_pdf(
        [
            [LOGO, BADGE, (56.0, 283.0, 200.0, 1)],
            [LOGO, BADGE, (43.0, 401.0, 150.0, 2), (323.0, 401.0, 150.0, 3)],
            [LOGO, BADGE],
        ]
    )
    assert len(read_pdf_photos(pdf)) == 3


def test_different_photos_in_the_same_place_on_two_pages_are_kept() -> None:
    pdf = images_pdf([[(56.0, 283.0, 200.0, 1)], [(56.0, 283.0, 200.0, 2)]])
    assert len(read_pdf_photos(pdf)) == 2


def test_one_page_form_keeps_every_large_image() -> None:
    assert len(read_pdf_photos(images_pdf([[LOGO, (56.0, 283.0, 200.0, 1)]]))) == 2


def test_extraction_is_deterministic(hydrant: Extraction) -> None:
    again = extract(form_pdf("hydrant-900101"), Template.HYDRANT_REPORT)
    assert again.test == hydrant.test


def test_with_pump_is_read_from_the_pressures() -> None:
    pdf = pdf_from_rows(
        "REDMEN HYDRANT FLOW TESTING REPORT",
        [
            ["Pressure at hydrant (static)", "500 kPa"],
            ["Pressure at hydrant (flowing)", "650 kPa with pump"],
        ],
    )
    report = extract(pdf, Template.HYDRANT_REPORT).test.report
    assert report is not None
    assert report.with_pump is True


def test_goformz_hydrant_label_wording() -> None:
    # GoFormz prints the duty label without brackets and "DISADVANTAGE" without the "d".
    pdf = pdf_from_rows(
        "REDMEN HYDRANT FLOW TESTING REPORT",
        [
            ["SYSTEM DUTY REQUIREMENTS AS PER HYDRANT BLOCK PLAN:", "12l/s at 250kpa"],
            ["LOCATION OF MOST HYDRAULICALLY DISADVANTAGE HYDRANT:", "Rear hydrant"],
        ],
        wide=True,
    )
    extraction = extract(pdf, Template.HYDRANT_REPORT)
    duty = extraction.test.duty
    assert (duty.flow.value, duty.pressure.value) == (Decimal(720), Decimal(250))
    report = extraction.test.report
    assert report is not None
    assert report.most_disadvantaged_location == "Rear hydrant"
    found = codes(extraction)
    assert "duty" not in found
    assert "report.most_disadvantaged_location" not in found


def test_blank_hydrant_job_number_is_read_from_the_form_name_and_does_not_block() -> None:
    data = blank_job_hydrant_pdf()
    provenance = Provenance(adapter="pdf", message_id=None, sha256="0" * 64, ref="form.pdf")
    extraction = PdfFormExtractor().extract(
        data, Template.HYDRANT_REPORT, provenance, form_name=GOFORMZ_HYDRANT_NAME
    )
    assert extraction.test.job_number == "900808"
    assert codes(extraction)["job_number"] == {JOB_FROM_FORM_NAME}
    rules = load_rules(REPO_ROOT / "rules" / "hydrant.toml")
    result = check_completeness(extraction.test, rules, extraction.images, StubSubjectChecker())
    assert "job_number" not in {flag.field for flag in result.flags}


def test_without_a_form_name_a_blank_job_number_stays_blank() -> None:
    extraction = extract(blank_job_hydrant_pdf(), Template.HYDRANT_REPORT)
    assert extraction.test.job_number is None
    assert JOB_FROM_FORM_NAME not in codes(extraction).get("job_number", set())


def test_unclear_values_are_flagged_and_kept_raw() -> None:
    pdf = pdf_from_rows(
        "REDMEN HYDRANT FLOW TESTING REPORT",
        [["Pressure at hydrant (static)", "600"], ["Result", "about 12"]],
    )
    extraction = extract(pdf, Template.HYDRANT_REPORT)
    report = extraction.test.report
    assert report is not None
    assert (report.static_pressure.value, report.static_pressure.raw) == (None, "600")
    found = codes(extraction)
    assert UNIT_MISSING in found["report.static_pressure"]
    assert found["report.result"]


def test_missing_labels_are_flagged_and_blank() -> None:
    extraction = extract(form_pdf("hydrant-900606"), Template.HYDRANT_REPORT)
    report = extraction.test.report
    assert report is not None
    assert report.static_pressure.is_blank
    assert LABEL_NOT_FOUND in codes(extraction)["report.static_pressure"]
    assert all(flag.severity is Severity.ADVISORY for flag in extraction.flags)


# --- Sprinkler Flow Testing Sheet ---------------------------------------------------------------


def test_sheet_header(sheet: Extraction) -> None:
    test = sheet.test
    assert (test.template, test.job_number, test.annubar_mm, test.pumps) == (
        Template.SPRINKLER_SHEET,
        "900101",
        50,
        True,
    )
    assert test.report is None
    assert test.probe == "1"
    assert test.photos == ()
    assert test.duty.flow.value == Decimal(500)
    assert test.duty.pressure.value == Decimal(300)


def test_sheet_rows_skip_unfilled_printed_rows(sheet: Extraction) -> None:
    assert [row.inches_hg for row in sheet.test.sprinkler_rows] == [1, 2, 3]


def test_sheet_row_columns(sheet: Extraction) -> None:
    first = sheet.test.sprinkler_rows[0]
    assert first.discharge_kpa.value == Decimal(700)
    assert first.pump1_discharge_kpa.value == Decimal(720)
    assert first.pump1_suction_kpa.value == Decimal(-10)
    assert first.pump2_discharge_kpa.is_blank
    assert first.engine_temp.value == Decimal(80)
    assert first.oil_pressure_kpa.value == Decimal(350)
    assert first.rpm.value == Decimal(1500)
    assert first.flow_rate_on_form.value == Decimal(210)
    assert first.flow_l_per_min.value == Decimal("213.1")
    third = sheet.test.sprinkler_rows[2]
    assert third.pump1_discharge_kpa.is_blank


def test_complete_sheet_has_no_flags(sheet: Extraction) -> None:
    assert sheet.flags == ()


def test_50mm_sheet_flow_is_unchanged(sheet: Extraction) -> None:
    flows = [row.flow_l_per_min.value for row in sheet.test.sprinkler_rows]
    assert flows == [
        Decimal("213.1"),
        Decimal("301.3689101417065548996398671"),
        Decimal("369.1000270929277512506988155"),
    ]


def annubar_sheet(annubar: str | None, inches: str = "1") -> Extraction:
    header = ["Job #", "900111"] + (["Annubar size", annubar] if annubar is not None else [])
    pdf = pdf_from_rows(
        "Redmen Sprinkler Flow Testing Sheet",
        [header],
        table={"columns": SHEET_COLUMNS, "rows": [[inches, "700"]]},
        wide=True,
    )
    return extract(pdf, Template.SPRINKLER_SHEET)


@pytest.mark.parametrize(("annubar", "size"), [("80mm", 80), ("150mm", 150), (None, None)])
def test_unsupported_or_missing_annubar_gives_blank_flow(
    annubar: str | None, size: int | None
) -> None:
    extraction = annubar_sheet(annubar)
    assert extraction.test.annubar_mm == size
    assert extraction.test.sprinkler_rows[0].flow_l_per_min.is_blank
    # The annubar flags are attached by curves and prefill, not repeated by extraction.
    found = {flag.code for flag in extraction.flags}
    assert not found & {UNSUPPORTED_ANNUBAR_SIZE, ANNUBAR_SIZE_MISSING}


def test_flow_sizes_come_from_flow_module(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(ANNUBAR_FLOW_COEFFICIENTS, 80, Decimal(400))
    flow = annubar_sheet("80mm", inches="4").test.sprinkler_rows[0].flow_l_per_min
    assert flow.value == Decimal(800)


def test_missing_table_and_columns_are_flagged() -> None:
    no_table = pdf_from_rows("Redmen Sprinkler Flow Testing Sheet", [["Job #", "900112"]])
    assert TABLE_NOT_FOUND in codes(extract(no_table, Template.SPRINKLER_SHEET))["sprinkler_rows"]
    partial = pdf_from_rows(
        "Redmen Sprinkler Flow Testing Sheet",
        [["Job #", "900113"]],
        table={"columns": SHEET_COLUMNS[:3], "rows": [["1", "700", "720"]]},
        wide=True,
    )
    extraction = extract(partial, Template.SPRINKLER_SHEET)
    assert TABLE_COLUMN_NOT_FOUND in codes(extraction)["sprinkler_rows.pump1_suction_kpa"]
    assert extraction.test.sprinkler_rows[0].pump1_discharge_kpa.value == Decimal(720)


@pytest.mark.parametrize(
    ("raw", "expected"), [("Yes", True), ("no", False), ("2", True), ("0", False), ("N", False)]
)
def test_pumps_values(raw: str, expected: bool) -> None:
    pdf = pdf_from_rows("Redmen Sprinkler Flow Testing Sheet", [["Pumps", raw]])
    assert extract(pdf, Template.SPRINKLER_SHEET).test.pumps is expected


def test_unclear_pumps_value_is_flagged() -> None:
    pdf = pdf_from_rows("Redmen Sprinkler Flow Testing Sheet", [["Pumps", "maybe"]])
    extraction = extract(pdf, Template.SPRINKLER_SHEET)
    assert extraction.test.pumps is None
    assert codes(extraction)["pumps"]


# --- GoFormz layouts: values below or around their labels ----------------------------------------
# Positions and fonts copy the real GoFormz PDFs (printed labels bold, filled-in values regular);
# the values are made up.

GOFORMZ_SHEET_HEADER = [
    printed(21, 120, "SITE"),
    printed(243, 120, "DATE"),
    printed(354, 120, "JOB#"),
    filled(244, 131, "05-12-2026"),
    filled(355, 131, "900808"),
    printed(21, 147, "ANNUBAR SIZE"),
    printed(243, 147, "PROBE"),
    printed(354, 147, "PUMPS"),
    printed(420, 154.5, "YES", size=10),
    printed(505, 154.5, "NO", size=10),
    filled(22, 159, "50mm"),
    filled(244, 159, "50"),
    # A value further down whose column edge sits just left of PUMPS: never read as Pumps.
    filled(352, 183, "274"),
]


def test_sheet_header_values_below_their_labels() -> None:
    test = extract(placed_pdf([GOFORMZ_SHEET_HEADER]), Template.SPRINKLER_SHEET).test
    assert (test.job_number, test.test_date, test.site) == ("900808", date(2026, 12, 5), None)
    assert (test.annubar_mm, test.probe) == (50, "50")


def test_printed_options_under_a_label_are_not_its_value() -> None:
    extraction = extract(placed_pdf([GOFORMZ_SHEET_HEADER]), Template.SPRINKLER_SHEET)
    assert extraction.test.pumps is None
    assert "pumps" not in codes(extraction)


GOFORMZ_HYDRANT = [
    printed(55, 187, "DATE:"),
    filled(96, 188, "05-12-2026", size=10),
    printed(406, 187, "JOB NUMBER:"),
    filled(158, 210.7, "Example House - Sample Living", size=10),
    printed(55, 213.8, "SITE / ADDRESS:"),
    filled(158, 221.4, "12 Example Road, Sampleton NSW 2000", size=10),
    printed(55, 317, "RESULT:"),
    filled(235, 346.6, "6.5L/s @ 340kpa", size=19.5),
    printed(55, 380, "PHOTO:"),
]


def test_hydrant_values_around_and_below_their_labels() -> None:
    test = extract(placed_pdf([GOFORMZ_HYDRANT]), Template.HYDRANT_REPORT).test
    assert test.site == "Example House - Sample Living 12 Example Road, Sampleton NSW 2000"
    assert test.test_date == date(2026, 12, 5)
    assert test.report is not None
    assert (test.report.result.flow.value, test.report.result.pressure.value) == (
        Decimal("390.0"),
        Decimal(340),
    )


def test_blank_label_with_nothing_in_its_column_stays_blank() -> None:
    extraction = extract(placed_pdf([GOFORMZ_HYDRANT]), Template.HYDRANT_REPORT)
    assert extraction.test.job_number is None
    assert LABEL_NOT_FOUND not in codes(extraction).get("job_number", set())


def goformz_duty(flow: str | None, pressure: str | None) -> Extraction:
    """The sheet duty as GoFormz prints it: a flow box and a pressure box either side of the
    large printed "L/M @ KPA", under the "DUTY REQUIREMENTS" label."""
    items = [printed(21, 176, "DUTY REQUIREMENTS"), printed(241, 179.3, "L/M @ KPA", size=20)]
    if flow is not None:
        items.append(filled(225, 182.6, flow, size=6.8))
    if pressure is not None:
        items.append(filled(352, 182.6, pressure, size=6.8))
    return extract(placed_pdf([items]), Template.SPRINKLER_SHEET)


def sheet_check_codes(extraction: Extraction) -> set[tuple[str, str | None]]:
    rules = load_rules(REPO_ROOT / "rules" / "sprinkler.toml")
    result = check_completeness(extraction.test, rules, extraction.images, StubSubjectChecker())
    return {(flag.code, flag.field) for flag in result.flags}


def test_sheet_duty_from_the_two_boxes_either_side_of_the_units() -> None:
    extraction = goformz_duty("315", "280")
    duty = extraction.test.duty
    assert (duty.flow.value, duty.pressure.value) == (Decimal(315), Decimal(280))
    assert duty.raw == "315 L/M @ 280 KPA"
    assert "duty" not in codes(extraction)


def test_sheet_duty_with_one_box_blank_is_unreadable_not_guessed() -> None:
    extraction = goformz_duty("315", None)
    duty = extraction.test.duty
    assert (duty.flow.value, duty.pressure.value) == (Decimal(315), None)
    assert ("UNREADABLE_VALUE", "duty") in sheet_check_codes(extraction)


def test_sheet_duty_with_both_boxes_blank_is_required_blank() -> None:
    extraction = goformz_duty(None, None)
    assert extraction.test.duty.is_blank
    assert ("REQUIRED_BLANK", "duty") in sheet_check_codes(extraction)


GOFORMZ_PUMPS = [
    printed(354, 147, "PUMPS"),
    printed(420, 154.5, "YES", size=10),
    printed(505, 154.5, "NO", size=10),
]
YES_BOX, NO_BOX = (449.0, 148.0, 18.0), (527.5, 148.0, 18.0)


def pumps_ticked(yes: bool, no: bool) -> Extraction:
    boxes = [(*YES_BOX, yes), (*NO_BOX, no)]
    return extract(placed_pdf([GOFORMZ_PUMPS], boxes), Template.SPRINKLER_SHEET)


def test_tick_boxes_are_found_with_their_tick() -> None:
    boxes = read_pdf_text(placed_pdf([GOFORMZ_PUMPS], [(*YES_BOX, True), (*NO_BOX, False)])).boxes
    assert [(round(box.x0), box.ticked) for box in boxes] == [(449, True), (528, False)]


@pytest.mark.parametrize(("yes", "no", "expected"), [(True, False, True), (False, True, False)])
def test_pumps_from_the_ticked_box(yes: bool, no: bool, expected: bool) -> None:
    extraction = pumps_ticked(yes, no)
    assert extraction.test.pumps is expected
    assert "pumps" not in codes(extraction)


def test_pumps_with_no_box_ticked_stays_blank() -> None:
    extraction = pumps_ticked(False, False)
    assert extraction.test.pumps is None
    assert ("REQUIRED_BLANK", "pumps") in sheet_check_codes(extraction)


def test_pumps_with_both_boxes_ticked_is_flagged_not_guessed() -> None:
    extraction = pumps_ticked(True, True)
    assert extraction.test.pumps is None
    assert codes(extraction)["pumps"] == {"AMBIGUOUS_VALUE"}


# The readings table as GoFormz prints it: each heading stacked over several lines, rows about 46 pt
# apart, and some readings drawn a few points below their row number. Readings are made up.
GOFORMZ_TABLE_HEADINGS = [
    *(printed(x, 203.8, text) for x, text in [(146, "PUMP 1"), (201, "PUMP 1"), (256, "PUMP 2")]),
    *(printed(x, 203.8, text) for x, text in [(311, "PUMP 2"), (429, "OIL")]),
    *(printed(x, 207, text) for x, text in [(24, "INCHES OF"), (82, "DISCHARGE"), (366, "ENGINE")]),
    printed(524, 207, "FLOW RATE"),
    *(printed(x, 211.8, text) for x, text in [(137, "DISCHARGE"), (198, "SUCTION")]),
    *(printed(x, 211.8, text) for x, text in [(247, "DISCHARGE"), (308, "SUCTION")]),
    *(printed(x, 211.8, text) for x, text in [(414, "PRESSURE"), (478, "RPM\u2019S")]),
    *(printed(x, 216.6, text) for x, text in [(26, "MERCURY"), (98, "KPA"), (370, "TEMP")]),
    printed(541, 216.6, "L/M"),
    *(printed(x, 219.8, "KPA") for x in (153, 208, 263, 318, 428)),
]
ROW_TOPS = {1: 246.3, 2: 292.1, 3: 337.9, 4: 383.7, 5: 429.5, 6: 475.3}
READING_X = {"discharge": 100, "pump1": 155, "engine": 377, "oil": 430, "rpm": 483}


def goformz_table(readings: list[tuple[float, str, str]]) -> Extraction:
    """(top, column, value) readings under the stacked headings, row numbers 1 to 6 printed."""
    items = [*GOFORMZ_TABLE_HEADINGS]
    items += [printed(39, top, str(number), size=10) for number, top in ROW_TOPS.items()]
    items += [filled(READING_X[column], top, value) for top, column, value in readings]
    return extract(placed_pdf([items]), Template.SPRINKLER_SHEET)


def pumped(top: float, pump: str, temp: str, oil: str, rpm: str) -> list[tuple[float, str, str]]:
    return [(top, "pump1", pump), (top, "engine", temp), (top, "oil", oil), (top, "rpm", rpm)]


def test_stacked_headings_and_readings_below_their_row_number() -> None:
    extraction = goformz_table(
        [
            (ROW_TOPS[1], "discharge", "610"),
            *pumped(ROW_TOPS[2], "430", "35", "410", "1790"),
            *pumped(ROW_TOPS[4] + 3.3, "425", "36", "395", "1785"),
            *pumped(ROW_TOPS[6], "420", "37", "385", "1780"),
        ]
    )
    assert "sprinkler_rows" not in codes(extraction)
    read = {
        row.inches_hg: (
            row.discharge_kpa.value,
            row.pump1_discharge_kpa.value,
            row.engine_temp.value,
            row.oil_pressure_kpa.value,
            row.rpm.value,
        )
        for row in extraction.test.sprinkler_rows
    }
    assert read == {
        1: (Decimal(610), None, None, None, None),
        2: (None, Decimal(430), Decimal(35), Decimal(410), Decimal(1790)),
        4: (None, Decimal(425), Decimal(36), Decimal(395), Decimal(1785)),
        6: (None, Decimal(420), Decimal(37), Decimal(385), Decimal(1780)),
    }


def test_reading_between_two_rows_is_flagged_not_placed() -> None:
    extraction = goformz_table([(ROW_TOPS[1], "discharge", "610"), (315.0, "pump1", "430")])
    assert [row.inches_hg for row in extraction.test.sprinkler_rows] == [1]
    assert codes(extraction)["sprinkler_rows"] == {TABLE_VALUE_OUTSIDE_ROW}


def test_header_below_label_is_read_for_filing() -> None:
    text = read_pdf_text(placed_pdf([GOFORMZ_SHEET_HEADER]))
    header = read_header(text, Template.SPRINKLER_SHEET)
    assert (header.job_number, header.site, header.test_date) == ("900808", None, "05-12-2026")


# --- Sprinkler test report ----------------------------------------------------------------------


def test_sprinkler_test_keeps_the_unlabelled_pass_but_never_uses_it(
    sprinkler_test: Extraction,
) -> None:
    assert sprinkler_test.test.unlabelled_entries == ("PASS",)
    [flag] = [flag for flag in sprinkler_test.flags if flag.code == UNLABELLED_ENTRY]
    assert (flag.severity, flag.observed) == (Severity.INFO, "PASS")


def test_sprinkler_test_readings(sprinkler_test: Extraction) -> None:
    report = sprinkler_test.test.report
    assert report is not None
    assert sprinkler_test.test.kind is FormKind.SPRINKLER
    assert report.static_pressure.value == Decimal(500)
    assert report.result.is_blank
    assert UNIT_MISSING in codes(sprinkler_test)["report.flowing_pressure"]
    assert len(sprinkler_test.test.photos) == 1


# --- Into the checks and the verdict ------------------------------------------------------------


def test_extracted_forms_feed_the_completeness_check(
    hydrant: Extraction, sprinkler_test: Extraction
) -> None:
    hydrant_rules = load_rules(REPO_ROOT / "rules" / "hydrant.toml")
    sprinkler_rules = load_rules(REPO_ROOT / "rules" / "sprinkler.toml")
    complete = check_completeness(hydrant.test, hydrant_rules, hydrant.images, StubSubjectChecker())
    assert complete.suggestion is CompletenessSuggestion.SUGGEST_COMPLETE
    assert len(complete.photos) == 3
    incomplete = check_completeness(
        sprinkler_test.test, sprinkler_rules, sprinkler_test.images, StubSubjectChecker()
    )
    assert incomplete.suggestion is CompletenessSuggestion.SUGGEST_INCOMPLETE


def test_extracted_sheet_feeds_the_verdict(sheet: Extraction) -> None:
    mapping = load_curve_mapping(REPO_ROOT / "mappings" / "curves.toml")
    result = suggest_for_flow_test(sheet.test, mapping)
    # Demand 500 L/min; the readings reach about 369 L/min, so every tested curve stops short.
    assert result.suggestion is Suggestion.FAIL
    assert {"town main", "pump 1"} <= {curve.name for curve in result.curves}
