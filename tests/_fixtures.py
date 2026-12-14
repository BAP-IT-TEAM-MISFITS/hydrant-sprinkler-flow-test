"""Builds synthetic PDFs and the synthetic mailbox from the text specs in fixtures/synthetic/.

Everything is generated into a temporary folder at test time; nothing binary is committed.
"""

import io
import tomllib
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

from tests._scan import REPO_ROOT

SYNTHETIC = REPO_ROOT / "fixtures" / "synthetic"
FORMS = SYNTHETIC / "forms"

COLUMNS = (50.0, 190.0, 330.0, 420.0)
CELL_GAP = 12.0
FONT = "Helvetica"
FONT_SIZE = 10
TOP = 800.0
LINE_HEIGHT = 20.0
EML_DATE = "Tue, 01 Dec 2026 09:00:00 +1100"


def _spec(path: Path) -> dict[str, Any]:
    with path.open("rb") as handle:
        return tomllib.load(handle)


def pdf_from_rows(title: str, rows: list[list[str]], scan: bool = False) -> bytes:
    """A one-page PDF. Byte-identical for the same input (reportlab invariant mode)."""
    buffer = io.BytesIO()
    page = canvas.Canvas(buffer, invariant=1)
    if scan:
        page.rect(50, 400, 400, 300, fill=1)
    if title:
        page.setFont("Helvetica-Bold", 14)
        page.drawString(COLUMNS[0], TOP, title)
    page.setFont(FONT, FONT_SIZE)
    y = TOP - 2 * LINE_HEIGHT
    for row in rows:
        x_end = 0.0
        for index, cell in enumerate(row):
            x = max(COLUMNS[min(index, len(COLUMNS) - 1)], x_end + CELL_GAP)
            if cell:
                page.drawString(x, y, cell)
            x_end = x + stringWidth(cell, FONT, FONT_SIZE)
        y -= LINE_HEIGHT
    page.showPage()
    page.save()
    return buffer.getvalue()


def form_pdf(name: str) -> bytes:
    spec = _spec(FORMS / f"{name}.toml")
    return pdf_from_rows(spec["title"], spec["rows"], spec.get("scan", False))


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
