"""The text layer of a PDF, as lines of positioned words (pdfplumber). No OCR."""

import io
from typing import Any, Final

import pdfplumber
from pdfminer.pdfparser import PDFSyntaxError
from pdfplumber.utils.exceptions import PdfminerException

from hsft.models import Record

# Words whose tops differ by no more than this (points) are on the same printed line.
LINE_TOLERANCE: Final = 3.0


class PdfUnreadableError(ValueError):
    """The bytes could not be opened as a PDF."""


class Word(Record):
    x0: float
    text: str


class TextLine(Record):
    page: int
    top: float
    words: tuple[Word, ...]

    @property
    def text(self) -> str:
        return " ".join(word.text for word in self.words)


class PdfText(Record):
    lines: tuple[TextLine, ...]

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)

    @property
    def has_text(self) -> bool:
        return bool(self.lines)


def _lines(page_number: int, words: list[dict[str, Any]]) -> list[TextLine]:
    rows: list[list[dict[str, Any]]] = []
    for word in sorted(words, key=lambda item: (float(item["top"]), float(item["x0"]))):
        if rows and abs(float(word["top"]) - float(rows[-1][0]["top"])) <= LINE_TOLERANCE:
            rows[-1].append(word)
        else:
            rows.append([word])
    return [
        TextLine(
            page=page_number,
            top=float(row[0]["top"]),
            words=tuple(
                Word(x0=float(word["x0"]), text=str(word["text"]))
                for word in sorted(row, key=lambda item: float(item["x0"]))
            ),
        )
        for row in rows
    ]


def read_pdf_text(data: bytes) -> PdfText:
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            lines = [
                line
                for number, page in enumerate(pdf.pages, start=1)
                for line in _lines(number, page.extract_words())
            ]
    except (PdfminerException, PDFSyntaxError, ValueError, KeyError, TypeError) as error:
        raise PdfUnreadableError("the PDF could not be read") from error
    return PdfText(lines=tuple(lines))
