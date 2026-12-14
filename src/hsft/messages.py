"""Message sources. The pilot reads a local drop folder of exported .eml and .pdf files.

The live technical inbox is never touched; its platform is unverified, so only the interface is
stated here.
"""

import hashlib
from collections.abc import Iterator
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from pathlib import Path
from typing import Protocol

from hsft.models import Record

PDF_MAGIC = b"%PDF-"


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Attachment(Record):
    name: str | None
    content_type: str
    data: bytes

    @property
    def sha256(self) -> str:
        return sha256_of(self.data)

    @property
    def is_pdf(self) -> bool:
        return self.data.startswith(PDF_MAGIC)


class Message(Record):
    """One message. A loose PDF is a message with no headers and one attachment."""

    source: str
    sha256: str
    message_id: str | None
    sender: str | None
    subject: str | None
    attachments: tuple[Attachment, ...]


class UnreadableItem(Record):
    """Something in the source that is not a message."""

    source: str
    reason: str


class MessageSource(Protocol):
    def read(self) -> Iterator[Message | UnreadableItem]: ...


def _header(message: EmailMessage, name: str) -> str | None:
    value = message.get(name)
    return str(value).strip() if value is not None else None


def _attachments(message: EmailMessage) -> tuple[Attachment, ...]:
    """Leaf parts with a file name or a PDF type, including those of forwarded messages."""
    found: list[Attachment] = []
    for part in message.walk():
        if part.is_multipart() or part.get_content_type() == "message/rfc822":
            continue
        name = part.get_filename()
        if name is None and part.get_content_type() != "application/pdf":
            continue
        payload = part.get_payload(decode=True)
        if isinstance(payload, bytes):
            found.append(Attachment(name=name, content_type=part.get_content_type(), data=payload))
    return tuple(found)


class DirectoryMessageSource:
    """Reads .eml and .pdf files from a folder, in file name order. Never writes to it."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def read(self) -> Iterator[Message | UnreadableItem]:
        for path in sorted(item for item in self.folder.iterdir() if item.is_file()):
            suffix = path.suffix.lower()
            if suffix not in {".eml", ".pdf"}:
                yield UnreadableItem(source=path.name, reason="not an .eml or .pdf file")
                continue
            data = path.read_bytes()
            if suffix == ".pdf":
                attachment = Attachment(name=path.name, content_type="application/pdf", data=data)
                yield Message(
                    source=path.name,
                    sha256=sha256_of(data),
                    message_id=None,
                    sender=None,
                    subject=None,
                    attachments=(attachment,),
                )
                continue
            parsed = BytesParser(policy=policy.default).parsebytes(data)
            yield Message(
                source=path.name,
                sha256=sha256_of(data),
                message_id=_header(parsed, "Message-ID"),
                sender=_header(parsed, "From"),
                subject=_header(parsed, "Subject"),
                attachments=_attachments(parsed),
            )
