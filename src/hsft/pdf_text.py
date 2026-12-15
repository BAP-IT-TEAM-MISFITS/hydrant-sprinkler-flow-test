"""The text layer of a PDF, as lines of positioned words (pdfplumber). No OCR."""

import io
from typing import Any, Final

import pdfplumber
from pdfminer.pdfparser import PDFSyntaxError
from pdfplumber.utils.exceptions import PdfminerException

from hsft.models import Record

# Words whose tops differ by no more than this (points) are on the same printed line.
LINE_TOLERANCE: Final = 3.0
# A space glyph overlapping a glyph of another font by more than this (points) is padding.
OVERLAP_TOLERANCE: Final = 0.1
# Images smaller than this (points, either side) are logos or icons, not photos.
MIN_PHOTO_POINTS: Final = 72.0
# Photos are rendered from the page at this resolution, so blur scores are comparable.
PHOTO_DPI: Final = 150


class PdfUnreadableError(ValueError):
    """The bytes could not be opened as a PDF."""


class Word(Record):
    x0: float
    x1: float
    text: str
    font: str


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
                Word(
                    x0=float(word["x0"]),
                    x1=float(word["x1"]),
                    text=str(word["text"]),
                    font=str(word["fontname"]),
                )
                for word in sorted(row, key=lambda item: float(item["x0"]))
            ),
        )
        for row in rows
    ]


def _pads(space: dict[str, Any], glyph: dict[str, Any]) -> bool:
    """A space glyph printed over a glyph of another font. A word space kerned into its
    neighbour is in the same font, and stays."""
    return (
        space["fontname"] != glyph["fontname"]
        and float(space["x0"]) < float(glyph["x1"]) - OVERLAP_TOLERANCE
        and float(space["x1"]) > float(glyph["x0"]) + OVERLAP_TOLERANCE
        and float(space["top"]) < float(glyph["bottom"])
        and float(space["bottom"]) > float(glyph["top"])
    )


def _without_padding(page: Any) -> Any:
    """The page without padding: GoFormz pads each label with no-break spaces in the label font
    that run under the value; left in, they split "720" into "7" and "20"."""
    printed = [char for char in page.chars if not str(char["text"]).isspace()]

    def keep(obj: dict[str, Any]) -> bool:
        if obj.get("object_type") != "char" or not str(obj["text"]).isspace():
            return True
        return not any(_pads(obj, glyph) for glyph in printed)

    return page.filter(keep)


def _words(page: Any) -> list[dict[str, Any]]:
    """Words of the page. A change of font ends a word: once the padding is gone, a label and a
    value printed right after it (in another font) would otherwise run together."""
    words: list[dict[str, Any]] = _without_padding(page).extract_words(extra_attrs=["fontname"])
    return words


def read_pdf_text(data: bytes) -> PdfText:
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            lines = [
                line
                for number, page in enumerate(pdf.pages, start=1)
                for line in _lines(number, _words(page))
            ]
    except (PdfminerException, PDFSyntaxError, ValueError, KeyError, TypeError) as error:
        raise PdfUnreadableError("the PDF could not be read") from error
    return PdfText(lines=tuple(lines))


def read_pdf_photos(data: bytes) -> tuple[bytes, ...]:
    """Each photo on the pages, top to bottom and left to right, rendered as PNG bytes."""
    photos: list[bytes] = []
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            for page in pdf.pages:
                images = [
                    image
                    for image in page.images
                    if float(image["width"]) >= MIN_PHOTO_POINTS
                    and float(image["height"]) >= MIN_PHOTO_POINTS
                ]
                for image in sorted(images, key=lambda item: (item["top"], item["x0"])):
                    x0, top, x1, bottom = page.bbox
                    box = (
                        max(float(image["x0"]), x0),
                        max(float(image["top"]), top),
                        min(float(image["x1"]), x1),
                        min(float(image["bottom"]), bottom),
                    )
                    rendered = page.crop(box).to_image(resolution=PHOTO_DPI).original
                    buffer = io.BytesIO()
                    rendered.save(buffer, format="PNG")
                    photos.append(buffer.getvalue())
    except (PdfminerException, PDFSyntaxError, ValueError, KeyError, TypeError) as error:
        raise PdfUnreadableError("the PDF could not be read") from error
    return tuple(photos)
