"""Reading the text layer of a form PDF: title, and the header fields used for filing."""

import pytest

from hsft.forms import (
    JOB_FROM_FORM_NAME,
    LABEL_NOT_FOUND,
    job_from_form_name,
    mentions_flow_test,
    read_header,
    templates_in,
)
from hsft.models import Severity, Template
from hsft.pdf_text import PdfUnreadableError, read_pdf_text
from tests._fixtures import (
    BROKEN_PDF,
    form_pdf,
    kerned_label_pdf,
    padded_label_pdf,
    pdf_from_rows,
)


@pytest.mark.parametrize(
    ("title", "template"),
    [
        ("REDMEN HYDRANT FLOW TESTING REPORT", Template.HYDRANT_REPORT),
        ("Annual Hydrant Flow Testing", Template.HYDRANT_REPORT),
        ("Redmen Sprinkler Flow Testing Sheet", Template.SPRINKLER_SHEET),
        ("REDMEN SPRINKLER FLOW TEST", Template.SPRINKLER_TEST),
        ("Annual Sprinkler Flow Test", Template.SPRINKLER_TEST),
        ("redmen   sprinkler flow\ntesting sheet", Template.SPRINKLER_SHEET),
        # GoFormz prints the sheet title over two lines; "Redmen" is only in the logo image.
        ("SPRINKLER FLOW\nTESTING SHEET", Template.SPRINKLER_SHEET),
        ("Sprinkler Flow Testing Sheet", Template.SPRINKLER_SHEET),
    ],
)
def test_known_titles(title: str, template: Template) -> None:
    assert templates_in(title) == {template}


@pytest.mark.parametrize(
    "title", ["Redmen Sprinkler Flow Testing Sheet", "SPRINKLER FLOW\nTESTING SHEET"]
)
def test_sheet_title_is_not_read_as_the_test_title(title: str) -> None:
    assert templates_in(title) == {Template.SPRINKLER_SHEET}


def test_sheet_title_over_two_pdf_lines_without_redmen() -> None:
    pdf = pdf_from_rows("SPRINKLER FLOW", [["TESTING SHEET"], ["Job #", "900707"]])
    assert templates_in(read_pdf_text(pdf).text) == {Template.SPRINKLER_SHEET}


@pytest.mark.parametrize(
    "text", ["Quotation", "Hydrant flow test notes", "Sprinkler flow test notes", ""]
)
def test_no_known_title(text: str) -> None:
    assert templates_in(text) == set()


def test_two_titles_are_both_found() -> None:
    text = "REDMEN HYDRANT FLOW TESTING REPORT ... REDMEN SPRINKLER FLOW TEST"
    assert templates_in(text) == {Template.HYDRANT_REPORT, Template.SPRINKLER_TEST}


@pytest.mark.parametrize(
    ("text", "expected"),
    [("Hydrant flow test notes", True), ("sprinkler", True), ("flowtest", True), ("Quote", False)],
)
def test_mentions_flow_test(text: str, expected: bool) -> None:
    assert mentions_flow_test(text) is expected


def test_reads_text_lines_with_positions() -> None:
    text = read_pdf_text(form_pdf("hydrant-900101"))
    assert text.has_text
    assert text.lines[0].text == "REDMEN HYDRANT FLOW TESTING REPORT"
    assert "Job number 900101" in [line.text for line in text.lines]


@pytest.mark.parametrize(
    ("label", "value", "lead", "words"),
    [
        ("PRESSURE AT HYDRANT (Static):", "720kpa", None, ["720kpa"]),
        ("DATE:", "27-11-2026", None, ["27-11-2026"]),
        ("TIME:", "7:02 am", None, ["7:02", "am"]),
        # The value starts inside the first padding space: only the font change separates them.
        ("PRESSURE AT HYDRANT (Flowing):", "360kpa", 2.4, ["360kpa"]),
    ],
)
def test_label_padding_does_not_split_the_value(
    label: str, value: str, lead: float | None, words: list[str]
) -> None:
    [line] = read_pdf_text(padded_label_pdf([(label, value)], lead)).lines
    assert [word.text for word in line.words] == label.split() + words


@pytest.mark.parametrize(("first", "second"), [("DUTY", "REQUIREMENTS"), ("PUMP", "1")])
def test_kerned_space_in_one_font_still_ends_a_word(first: str, second: str) -> None:
    [line] = read_pdf_text(kerned_label_pdf(first, second, overlap=0.14)).lines
    assert [word.text for word in line.words] == [first, second]


def test_scan_has_no_text() -> None:
    assert not read_pdf_text(form_pdf("scan")).has_text


def test_broken_pdf_raises() -> None:
    with pytest.raises(PdfUnreadableError):
        read_pdf_text(BROKEN_PDF)


def test_hydrant_header() -> None:
    header = read_header(read_pdf_text(form_pdf("hydrant-900101")), Template.HYDRANT_REPORT)
    assert (header.job_number, header.site, header.test_date) == (
        "900101",
        "12 Example Road, Sampleton",
        "01-12-2026",
    )
    assert header.flags == ()


def test_sheet_value_stops_at_the_next_label() -> None:
    header = read_header(
        read_pdf_text(form_pdf("sprinkler-sheet-900101")), Template.SPRINKLER_SHEET
    )
    assert (header.job_number, header.site, header.test_date) == (
        "900101",
        "12 Example Road, Sampleton",
        "01-12-2026",
    )


def test_blank_values_stay_blank() -> None:
    header = read_header(
        read_pdf_text(form_pdf("sprinkler-sheet-900303")), Template.SPRINKLER_SHEET
    )
    assert (header.job_number, header.site, header.test_date) == ("900303", None, None)
    assert header.flags == ()


def test_label_without_space_still_matches() -> None:
    pdf = pdf_from_rows("Redmen Sprinkler Flow Testing Sheet", [["Job#", "900909"]])
    assert read_header(read_pdf_text(pdf), Template.SPRINKLER_SHEET).job_number == "900909"


def test_missing_label_is_flagged_not_guessed() -> None:
    pdf = pdf_from_rows("REDMEN HYDRANT FLOW TESTING REPORT", [["Job number", "900101"]])
    header = read_header(read_pdf_text(pdf), Template.HYDRANT_REPORT)
    assert (header.site, header.test_date) == (None, None)
    assert {(flag.code, flag.field) for flag in header.flags} == {
        (LABEL_NOT_FOUND, "site"),
        (LABEL_NOT_FOUND, "test_date"),
    }


# --- Job number from the GoFormz form name (D38) -------------------------------------------------

NAME = "900808 - REDMEN HYDRANT FLOW TESTING REPORT- Example Site Ryan - 01-12-2026.pdf"


def test_blank_hydrant_job_number_is_taken_from_the_form_name() -> None:
    job, flags = job_from_form_name(Template.HYDRANT_REPORT, None, NAME)
    assert job == "900808"
    [flag] = flags
    assert (flag.code, flag.severity, flag.field, flag.observed) == (
        JOB_FROM_FORM_NAME,
        Severity.ADVISORY,
        "job_number",
        NAME,
    )
    assert flag.message == "job number taken from form name"


@pytest.mark.parametrize(
    ("template", "job", "name"),
    [
        (Template.HYDRANT_REPORT, "900101", NAME),
        (Template.HYDRANT_REPORT, None, "REDMEN HYDRANT FLOW TESTING REPORT- 900808 - x.pdf"),
        (Template.HYDRANT_REPORT, None, "2753 - Richmond hydrant.pdf"),
        (Template.HYDRANT_REPORT, None, "900808-hydrant.pdf"),
        (Template.HYDRANT_REPORT, None, None),
        (
            Template.SPRINKLER_SHEET,
            None,
            "900808 - Redmen Sprinkler Flow Testing Sheet- 01-12-2026.pdf",
        ),
    ],
)
def test_form_name_is_not_used_otherwise(
    template: Template, job: str | None, name: str | None
) -> None:
    assert job_from_form_name(template, job, name) == (job, ())
