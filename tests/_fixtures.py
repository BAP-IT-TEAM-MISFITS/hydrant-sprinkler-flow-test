"""Builds synthetic PDFs and the synthetic mailbox from the text specs in fixtures/synthetic/.

Everything is generated into a temporary folder at test time; nothing binary is committed.
"""

import io
import tomllib
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

from tests._images import blurred_png, noise_png
from tests._scan import REPO_ROOT

SYNTHETIC = REPO_ROOT / "fixtures" / "synthetic"
FORMS = SYNTHETIC / "forms"

COLUMNS = (50.0, 190.0, 330.0, 420.0)
CELL_GAP = 12.0
FONT = "Helvetica"
FONT_SIZE = 10
LINE_HEIGHT = 20.0
TABLE_HEADER_SIZE = 6
TABLE_MARGIN = 40.0
PHOTO_SIZE = 120.0
PHOTO_GAP = 20.0
LOGO_SIZE = 30.0
PHOTOS = {"sharp": noise_png, "blurred": blurred_png}
EML_DATE = "Tue, 01 Dec 2026 09:00:00 +1100"


def _spec(path: Path) -> dict[str, Any]:
    with path.open("rb") as handle:
        return tomllib.load(handle)


def _draw_rows(page: canvas.Canvas, rows: list[list[str]], y: float) -> float:
    page.setFont(FONT, FONT_SIZE)
    for row in rows:
        x_end = 0.0
        for index, cell in enumerate(row):
            x = max(COLUMNS[min(index, len(COLUMNS) - 1)], x_end + CELL_GAP)
            if cell:
                page.drawString(x, y, cell)
            x_end = x + stringWidth(cell, FONT, FONT_SIZE)
        y -= LINE_HEIGHT
    return y


def _draw_table(page: canvas.Canvas, table: dict[str, Any], width: float, y: float) -> float:
    columns: list[str] = table["columns"]
    step = (width - 2 * TABLE_MARGIN) / len(columns)
    xs = [TABLE_MARGIN + index * step for index in range(len(columns))]
    page.setFont(FONT, TABLE_HEADER_SIZE)
    for x, label in zip(xs, columns, strict=True):
        page.drawString(x, y, label)
    y -= LINE_HEIGHT
    page.setFont(FONT, FONT_SIZE)
    for row in table["rows"]:
        for x, cell in zip(xs, row, strict=False):
            if cell:
                page.drawString(x, y, cell)
        y -= LINE_HEIGHT
    return y


def _draw_photos(page: canvas.Canvas, photos: list[str], y: float) -> None:
    y -= PHOTO_SIZE
    for index, name in enumerate(photos):
        image = ImageReader(io.BytesIO(PHOTOS[name](index)))
        page.drawImage(
            image, COLUMNS[0] + index * (PHOTO_SIZE + PHOTO_GAP), y, PHOTO_SIZE, PHOTO_SIZE
        )


def pdf_from_rows(
    title: str,
    rows: list[list[str]],
    scan: bool = False,
    *,
    table: dict[str, Any] | None = None,
    photos: list[str] | None = None,
    logo: bool = False,
    wide: bool = False,
) -> bytes:
    """A one-page PDF. Byte-identical for the same input (reportlab invariant mode)."""
    buffer = io.BytesIO()
    size = landscape(A4) if wide else A4
    page = canvas.Canvas(buffer, pagesize=size, invariant=1)
    top = size[1] - 42
    if scan:
        page.rect(50, 200, 400, 300, fill=1)
    if logo:
        logo_image = ImageReader(io.BytesIO(noise_png(99, size=16)))
        page.drawImage(logo_image, size[0] - 80, top - 10, LOGO_SIZE, LOGO_SIZE)
    if title:
        page.setFont("Helvetica-Bold", 14)
        page.drawString(COLUMNS[0], top, title)
    y = _draw_rows(page, rows, top - 2 * LINE_HEIGHT)
    if table:
        y = _draw_table(page, table, size[0], y - LINE_HEIGHT)
    if photos:
        _draw_photos(page, photos, y - LINE_HEIGHT)
    page.showPage()
    page.save()
    return buffer.getvalue()


PADDING = "\xa0"
PADDING_RUN = 6
LABEL_FONT = "Helvetica-BoldOblique"
VALUE_DROP = 1.5


def padded_label_pdf(fields: list[tuple[str, str]], lead: float | None = None) -> bytes:
    """GoFormz layout: each label is padded with no-break spaces in the label font, and the value,
    in another font about 1.5 pt lower, starts inside that padding, `lead` points after the label
    (default: two padding spaces)."""
    buffer = io.BytesIO()
    page = canvas.Canvas(buffer, pagesize=A4, invariant=1)
    y = A4[1] - 80
    gap = stringWidth(PADDING * 2, LABEL_FONT, FONT_SIZE) if lead is None else lead
    for label, value in fields:
        x = COLUMNS[0]
        page.setFont(LABEL_FONT, FONT_SIZE)
        page.drawString(x, y, label + PADDING * PADDING_RUN)
        x += stringWidth(label, LABEL_FONT, FONT_SIZE) + gap
        page.setFont(FONT, FONT_SIZE)
        page.drawString(x, y - VALUE_DROP, value)
        y -= LINE_HEIGHT
    page.showPage()
    page.save()
    return buffer.getvalue()


def kerned_label_pdf(first: str, second: str, overlap: float) -> bytes:
    """Two words of one label in one font, the space between them kerned `overlap` points into
    the first word, as GoFormz prints its own labels."""
    buffer = io.BytesIO()
    page = canvas.Canvas(buffer, pagesize=A4, invariant=1)
    y = A4[1] - 80
    page.setFont(LABEL_FONT, FONT_SIZE)
    page.drawString(COLUMNS[0], y, first)
    x = COLUMNS[0] + stringWidth(first, LABEL_FONT, FONT_SIZE) - overlap
    page.drawString(x, y, " " + second)
    page.showPage()
    page.save()
    return buffer.getvalue()


PRINTED_FONT = "Helvetica-Bold"
VALUE_FONT = "Helvetica"
# (x, top, text, font, size): top is measured down from the top of the page, as pdfplumber does.
Placed = tuple[float, float, str, str, float]


# (x, top, side, ticked): a tick box, ticked with a cross of two strokes as GoFormz draws it.
TickBox = tuple[float, float, float, bool]


def placed_pdf(pages: list[list[Placed]], boxes: list[TickBox] | None = None) -> bytes:
    """Text at exact positions, to copy a GoFormz layout: printed labels in one font, filled-in
    values in another, values beside, above or below their labels. Tick boxes go on page 1."""
    buffer = io.BytesIO()
    page = canvas.Canvas(buffer, pagesize=A4, invariant=1)
    for number, items in enumerate(pages):
        for x, top, text, font, size in items:
            page.setFont(font, size)
            page.drawString(x, A4[1] - top - size * 0.8, text)
        for x, top, side, ticked in (boxes or []) if number == 0 else []:
            bottom = A4[1] - top - side
            page.rect(x, bottom, side, side, stroke=1, fill=0)
            if ticked:
                page.line(x + 0.3, bottom + 0.7, x + side - 1.6, bottom + side - 1.2)
                page.line(x + 0.3, bottom + side - 1.2, x + side - 1.6, bottom + 0.7)
        page.showPage()
    page.save()
    return buffer.getvalue()


# A GoFormz form name starts with the job number (decision D38). Made-up job and site.
GOFORMZ_HYDRANT_NAME = (
    "900808 - REDMEN HYDRANT FLOW TESTING REPORT- Example Site Ryan - 01-12-2026.pdf"
)


def blank_job_hydrant_pdf() -> bytes:
    """A hydrant report whose job number field is printed but left blank."""
    rows = [["Job number", ""], ["Site / address", "12 Example Road"], ["Date", "01-12-2026"]]
    return pdf_from_rows("REDMEN HYDRANT FLOW TESTING REPORT", rows)


# (x, top, side, seed): a square noise image; the same seed is the same image.
PlacedImage = tuple[float, float, float, int]


def images_pdf(pages: list[list[PlacedImage]]) -> bytes:
    """Pages of images at exact positions, to copy GoFormz page furniture (a logo and a badge
    repeated on every page) around the photos."""
    buffer = io.BytesIO()
    page = canvas.Canvas(buffer, pagesize=A4, invariant=1)
    for items in pages:
        for x, top, side, seed in items:
            image = ImageReader(io.BytesIO(noise_png(seed, size=32)))
            page.drawImage(image, x, A4[1] - top - side, side, side)
        page.showPage()
    page.save()
    return buffer.getvalue()


def printed(x: float, top: float, text: str, size: float = 8) -> Placed:
    return (x, top, text, PRINTED_FONT, size)


def filled(x: float, top: float, text: str, size: float = 7) -> Placed:
    return (x, top, text, VALUE_FONT, size)


def form_pdf(name: str) -> bytes:
    spec = _spec(FORMS / f"{name}.toml")
    return pdf_from_rows(
        spec["title"],
        spec["rows"],
        spec.get("scan", False),
        table=spec.get("table"),
        photos=spec.get("photos"),
        logo=spec.get("logo", False),
        wide=spec.get("landscape", False),
    )


BROKEN_PDF = b"%PDF-1.4\nthis is not really a PDF\n"


def _attachment_bytes(attachment: dict[str, Any]) -> bytes:
    return BROKEN_PDF if attachment.get("broken") else form_pdf(attachment["form"])


def _email(item: dict[str, Any]) -> bytes:
    message = EmailMessage()
    message["From"] = item["from"]
    message["To"] = "Technical Inbox <technical@example.com>"
    message["Subject"] = item["subject"]
    message["Date"] = EML_DATE
    message["Message-ID"] = item["message_id"]
    message.set_content("Synthetic message for the HSFT intake tests.")
    holder = message
    if item.get("forwarded"):
        holder = EmailMessage()
        holder["From"] = "Forms <forms@example.com>"
        holder["Subject"] = item["subject"].removeprefix("Fwd: ")
        holder["Message-ID"] = "<forwarded-" + item["message_id"].lstrip("<")
        holder.set_content("Original message.")
    for attachment in item["attachments"]:
        holder.add_attachment(
            _attachment_bytes(attachment),
            maintype="application",
            subtype="pdf",
            filename=attachment["name"],
        )
    if holder is not message:
        message.add_attachment(holder)
    return message.as_bytes()


def build_mailbox(folder: Path) -> Path:
    """Write the synthetic inbox into `folder` and return it."""
    folder.mkdir(parents=True, exist_ok=True)
    for item in _spec(SYNTHETIC / "mailbox.toml")["items"]:
        target = folder / item["file"]
        if "text" in item:
            target.write_text(item["text"], encoding="utf-8")
        elif "form" in item:
            target.write_bytes(form_pdf(item["form"]))
        else:
            target.write_bytes(_email(item))
    return folder
