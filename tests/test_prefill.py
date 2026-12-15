"""Step 25 pre-fill payload: JSON plus a CSV paste block in the order of Ian's sheet.

Blanks stay blank and are listed in flags with the reason; nothing is guessed or carried over.
Pre-fill runs only for a form whose complete decision is recorded.
"""

import csv
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from hsft.checks import CompletenessSuggestion
from hsft.curves import DISCHARGE_BESIDE_PUMP_READING
from hsft.extract import Extraction, PdfFormExtractor
from hsft.forms import Classification
from hsft.ledger import Ledger, LedgerEntry
from hsft.models import Provenance, Template
from hsft.prefill import (
    NO_READINGS_TABLE,
    PROPOSED_UNCONFIRMED,
    RESULT_BLANK,
    PrefillMapping,
    PrefillPayload,
    PrefillRefusedError,
    build_prefill,
    load_prefill_mapping,
    write_prefill,
)
from tests._fixtures import form_pdf, pdf_from_rows
from tests._scan import REPO_ROOT
from tests.test_extract import SHEET_COLUMNS

AT = datetime(2026, 12, 1, 22, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def mapping() -> PrefillMapping:
    return load_prefill_mapping(REPO_ROOT / "mappings" / "prefill.toml")


def extracted(data: bytes, template: Template) -> Extraction:
    sha = hashlib.sha256(data).hexdigest()
    provenance = Provenance(adapter="pdf", message_id=None, sha256=sha, ref="form.pdf")
    return PdfFormExtractor().extract(data, template, provenance)


def entry_for(
    tmp_path: Path, extraction: Extraction, decide: bool | None = True, prefilled: bool = False
) -> LedgerEntry:
    sha = extraction.test.provenance.sha256
    ledger = Ledger(tmp_path / f"{sha[:8]}.json")
    template = extraction.test.template
    ledger.add_received(
        sha,
        source="x.eml",
        attachment="form.pdf",
        message_id=None,
        classification=Classification(template.kind.value.upper()),
        template=template,
        job_number=extraction.test.job_number,
        at=AT,
    )
    ledger.mark_filed(sha, "900101-x-hydrant-2026-12-01.pdf", at=AT)
    ledger.mark_checked(sha, CompletenessSuggestion.SUGGEST_COMPLETE, at=AT)
    if decide is not None:
        ledger.record_decision(sha, complete=decide, reviewer="Ian", at=AT)
    if prefilled:
        ledger.mark_prefilled(sha, at=AT)
    entry = ledger.get(sha)
    assert entry is not None
    return entry


def header(payload: PrefillPayload) -> dict[str, str]:
    return {cell.label: cell.value for cell in payload.header}


def flag_fields(payload: PrefillPayload) -> dict[str, str]:
    return {flag.field: flag.reason for flag in payload.flags}


@pytest.fixture(scope="module")
def sheet() -> Extraction:
    return extracted(form_pdf("sprinkler-sheet-900101"), Template.SPRINKLER_SHEET)


@pytest.fixture(scope="module")
def hydrant() -> Extraction:
    return extracted(form_pdf("hydrant-900101"), Template.HYDRANT_REPORT)


# --- Gate ---------------------------------------------------------------------------------------


def test_mapping_is_unconfirmed(mapping: PrefillMapping) -> None:
    assert mapping.sprinkler.status == mapping.hydrant.status == PROPOSED_UNCONFIRMED


def test_unknown_source_in_mapping_is_rejected(tmp_path: Path) -> None:
    text = (REPO_ROOT / "mappings" / "prefill.toml").read_text(encoding="utf-8")
    path = tmp_path / "prefill.toml"
    path.write_text(text.replace('source = "probe"', 'source = "colour"'), encoding="utf-8")
    with pytest.raises(ValueError, match="invalid pre-fill mapping"):
        load_prefill_mapping(path)


@pytest.mark.parametrize("decide", [None, False])
def test_refused_without_a_complete_decision(
    tmp_path: Path, mapping: PrefillMapping, hydrant: Extraction, decide: bool | None
) -> None:
    with pytest.raises(PrefillRefusedError, match="complete decision"):
        build_prefill(entry_for(tmp_path, hydrant, decide=decide), hydrant, mapping)


def test_allowed_again_after_prefill(
    tmp_path: Path, mapping: PrefillMapping, hydrant: Extraction
) -> None:
    entry = entry_for(tmp_path, hydrant, prefilled=True)
    assert build_prefill(entry, hydrant, mapping).job_number == "900101"


def test_refused_for_a_different_form(
    tmp_path: Path, mapping: PrefillMapping, hydrant: Extraction, sheet: Extraction
) -> None:
    with pytest.raises(ValueError, match="different form"):
        build_prefill(entry_for(tmp_path, hydrant), sheet, mapping)


# --- Sprinkler sheet ----------------------------------------------------------------------------


@pytest.fixture
def sheet_payload(tmp_path: Path, mapping: PrefillMapping, sheet: Extraction) -> PrefillPayload:
    return build_prefill(entry_for(tmp_path, sheet), sheet, mapping)


def test_sheet_header_values(sheet_payload: PrefillPayload) -> None:
    values = header(sheet_payload)
    assert values["Job #:"] == "900101"
    assert values["Address:"] == "12 Example Road, Sampleton"
    assert values["Date:"] == "01-12-2026"
    assert values["Annubar:"] == "50mm"
    assert values["Probe type:"] == "1"
    assert values["Equipment:"] == "Pumps: YES"
    assert values["Result:"] == ""
    assert sheet_payload.workbook == "sprinkler"
    assert sheet_payload.paste_at == "A16"


def test_sheet_paste_block_in_sheet_order(sheet_payload: PrefillPayload) -> None:
    assert sheet_payload.columns[0] == "A Annubar (Inches Mercury)"
    # Pumps is YES: the 3" row's only reading, under DISCHARGE KPA, goes under pump 1 (column E),
    # as in Ian's workbook for the trial job. Rows with both readings stay as printed.
    assert sheet_payload.rows == (
        ("1", "213.10", "", "700", "720", "1500", "", ""),
        ("2", "301.37", "", "680", "700", "1500", "", ""),
        ("3", "369.10", "", "", "650", "", "", ""),
    )


def test_sheet_demand_points(sheet_payload: PrefillPayload) -> None:
    point_a, point_b = sheet_payload.demand
    assert (point_a.point, point_a.cells, point_a.flow, point_a.pressure) == (
        "Demand Pt A",
        "J16:K16",
        "500",
        "300",
    )
    assert point_a.flow_unit == "L/min"
    assert (point_b.flow, point_b.pressure) == ("", "")


def test_sheet_blank_cells_are_flagged_by_column(sheet_payload: PrefillPayload) -> None:
    flags = flag_fields(sheet_payload)
    assert "1, 2, 3" in flags["sprinkler_rows.pump2_discharge_kpa"]
    assert "sprinkler_rows.pump1_discharge_kpa" not in flags
    assert "sprinkler_rows.discharge_kpa" not in flags


def test_sheet_rows_with_both_discharge_readings_are_flagged(sheet_payload: PrefillPayload) -> None:
    codes = {flag.field: flag.code for flag in sheet_payload.flags}
    for inches in (1, 2):
        field = f"sprinkler_rows[inches_hg={inches}].discharge_kpa"
        assert codes[field] == DISCHARGE_BESIDE_PUMP_READING


@pytest.mark.parametrize(("pumps", "d", "e"), [("YES", "", "650"), ("NO", "650", "")])
def test_plain_discharge_goes_under_pump_1_only_with_pumps(
    tmp_path: Path, mapping: PrefillMapping, pumps: str, d: str, e: str
) -> None:
    pdf = pdf_from_rows(
        "Redmen Sprinkler Flow Testing Sheet",
        [["Job #", "900122", "Annubar size", "50mm"], ["Pumps", pumps]],
        table={"columns": SHEET_COLUMNS, "rows": [["1", "650"], ["2", "", "450"]]},
        wide=True,
    )
    extraction = extracted(pdf, Template.SPRINKLER_SHEET)
    assert extraction.test.pumps is (pumps == "YES")
    payload = build_prefill(entry_for(tmp_path, extraction), extraction, mapping)
    assert [row[3:5] for row in payload.rows] == [(d, e), ("", "450")]
    blank = flag_fields(payload)["sprinkler_rows.discharge_kpa"].split(";")[0]
    assert blank == "blank in rows (inches of mercury) 2"


def test_sheet_lists_what_is_not_on_the_form_and_not_in_the_sheet(
    sheet_payload: PrefillPayload,
) -> None:
    assert {"Site:", "Location:", "Instrument used:", "Result:", "Technician Name:"} <= set(
        sheet_payload.not_on_form
    )
    assert "C Town Mains Suction Pressure (kPa)" in sheet_payload.not_on_form
    leftovers = {item.field for item in sheet_payload.not_in_sheet}
    assert {"sprinkler_rows.pump1_suction_kpa", "sprinkler_rows.engine_temp"} <= leftovers


def test_golden_flow_values(tmp_path: Path, mapping: PrefillMapping) -> None:
    pdf = pdf_from_rows(
        "Redmen Sprinkler Flow Testing Sheet",
        [["Job #", "900120", "Annubar size", "50mm"]],
        table={
            "columns": SHEET_COLUMNS,
            "rows": [["1", "700"], ["4", "690"], ["9", "680"], ["16", "670"]],
        },
        wide=True,
    )
    extraction = extracted(pdf, Template.SPRINKLER_SHEET)
    payload = build_prefill(entry_for(tmp_path, extraction), extraction, mapping)
    assert [row[1] for row in payload.rows] == ["213.10", "426.20", "639.30", "852.40"]


def test_other_annubar_sizes_leave_flow_blank_with_the_reason(
    tmp_path: Path, mapping: PrefillMapping
) -> None:
    pdf = pdf_from_rows(
        "Redmen Sprinkler Flow Testing Sheet",
        [["Job #", "900121", "Annubar size", "80mm"]],
        table={"columns": SHEET_COLUMNS, "rows": [["1", "700"]]},
        wide=True,
    )
    extraction = extracted(pdf, Template.SPRINKLER_SHEET)
    payload = build_prefill(entry_for(tmp_path, extraction), extraction, mapping)
    assert payload.rows[0][1] == ""
    assert "UNSUPPORTED_ANNUBAR_SIZE" in flag_fields(payload)["sprinkler_rows.flow_l_per_min"]


def test_every_blank_source_field_is_flagged(tmp_path: Path, mapping: PrefillMapping) -> None:
    pdf = pdf_from_rows("Redmen Sprinkler Flow Testing Sheet", [["Job #", "900122"]])
    extraction = extracted(pdf, Template.SPRINKLER_SHEET)
    payload = build_prefill(entry_for(tmp_path, extraction), extraction, mapping)
    flagged = set(flag_fields(payload))
    for cell in payload.header:
        if cell.source and not cell.value:
            assert cell.source in flagged
    assert "duty" in flagged
    assert "sprinkler_rows" in flagged


def test_sprinkler_test_report_has_no_readings_table(
    tmp_path: Path, mapping: PrefillMapping
) -> None:
    extraction = extracted(form_pdf("sprinkler-test-900505"), Template.SPRINKLER_TEST)
    payload = build_prefill(entry_for(tmp_path, extraction), extraction, mapping)
    assert payload.rows == ()
    assert NO_READINGS_TABLE in {flag.code for flag in payload.flags}
    assert header(payload)["Technician Name:"] == "Tester C"
    assert "PASS" not in json.dumps(payload.model_dump(mode="json"))


# --- Hydrant report -----------------------------------------------------------------------------


def test_hydrant_payload(tmp_path: Path, mapping: PrefillMapping, hydrant: Extraction) -> None:
    payload = build_prefill(entry_for(tmp_path, hydrant), hydrant, mapping)
    values = header(payload)
    assert values["Orifice:"] == "25mm"
    assert values["Technician Name:"] == "Tester A"
    assert values["System Minimum Req:"] == "10 L/s @ 250 kPa"
    assert values["Date:"] == "01-12-2026"
    assert payload.row_labels == ("Static", "Flow")
    assert payload.rows == (
        ("0", "", "600", "", "", "", "", ""),
        ("12", "", "400", "", "", "", "", ""),
    )
    point_a, point_b = payload.demand
    assert (point_a.cells, point_a.flow, point_a.pressure, point_a.flow_unit) == (
        "M11:N11",
        "10",
        "250",
        "L/s",
    )
    # Ian's workbook for the trial job has Demand Pt B beside Pt A, at O11:P11. Its value is not on
    # the form (OPEN_ITEMS 38), so it stays blank.
    assert (point_b.point, point_b.cells, point_b.flow, point_b.pressure) == (
        "Demand Pt B",
        "O11:P11",
        "",
        "",
    )
    assert payload.flags == ()
    leftovers = {item.field: item.value for item in payload.not_in_sheet}
    assert leftovers["report.flowing_pressure"] == "400 kPa"


def test_hydrant_with_pump_goes_under_pump_1(tmp_path: Path, mapping: PrefillMapping) -> None:
    pdf = pdf_from_rows(
        "REDMEN HYDRANT FLOW TESTING REPORT",
        [
            ["Job number", "900130"],
            ["Pressure at hydrant (static)", "500 kPa"],
            ["Result", "8 L/s @ 650 kPa with pump"],
        ],
    )
    extraction = extracted(pdf, Template.HYDRANT_REPORT)
    payload = build_prefill(entry_for(tmp_path, extraction), extraction, mapping)
    assert payload.rows == (
        ("0", "", "", "", "500", "", "", ""),
        ("8", "", "", "", "650", "", "", ""),
    )


def test_hydrant_blank_result_is_flagged(tmp_path: Path, mapping: PrefillMapping) -> None:
    pdf = pdf_from_rows(
        "REDMEN HYDRANT FLOW TESTING REPORT",
        [["Job number", "900131"], ["Pressure at hydrant (static)", "500 kPa"], ["Result", ""]],
    )
    extraction = extracted(pdf, Template.HYDRANT_REPORT)
    payload = build_prefill(entry_for(tmp_path, extraction), extraction, mapping)
    assert payload.rows[1] == ("", "", "", "", "", "", "", "")
    codes = {flag.field: flag.code for flag in payload.flags}
    assert codes["report.result.flow"] == RESULT_BLANK


def test_flow_in_litres_per_minute_is_shown_in_litres_per_second(
    tmp_path: Path, mapping: PrefillMapping
) -> None:
    pdf = pdf_from_rows(
        "REDMEN HYDRANT FLOW TESTING REPORT",
        [["Job number", "900132"], ["Result", "500 L/min @ 300 kPa"]],
    )
    extraction = extracted(pdf, Template.HYDRANT_REPORT)
    payload = build_prefill(entry_for(tmp_path, extraction), extraction, mapping)
    assert payload.rows[1][0] == "8.33"


# --- Writing ------------------------------------------------------------------------------------


def test_write_json_and_csv(tmp_path: Path, sheet_payload: PrefillPayload) -> None:
    json_path, csv_path = write_prefill(sheet_payload, tmp_path / "out")
    assert json_path.parent == tmp_path / "out" / "prefill"
    assert json_path.name.endswith("-prefill.json")
    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert data["mapping_status"] == PROPOSED_UNCONFIRMED
    assert data["paste_at"] == "A16"
    with csv_path.open(encoding="utf-8", newline="") as handle:
        rows = [tuple(row) for row in csv.reader(handle)]
    assert rows == list(sheet_payload.rows)
