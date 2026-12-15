"""The directory message source: .eml and .pdf drop folder, read-only."""

from pathlib import Path

from hsft.messages import DirectoryMessageSource, Message, UnreadableItem
from tests._fixtures import build_mailbox, form_pdf


def read_all(folder: Path) -> dict[str, Message | UnreadableItem]:
    return {item.source: item for item in DirectoryMessageSource(folder).read()}


def test_reads_eml_headers_and_pdf_attachment(tmp_path: Path) -> None:
    items = read_all(build_mailbox(tmp_path))
    message = items["01-hydrant.eml"]
    assert isinstance(message, Message)
    assert message.message_id == "<hsft-01@example.com>"
    assert message.sender == "Forms <forms@example.com>"
    assert message.subject == "Annual Hydrant Flow Testing - 900101"
    [attachment] = message.attachments
    assert attachment.name == "Annual Hydrant Flow Testing.pdf"
    assert attachment.is_pdf
    assert attachment.data == form_pdf("hydrant-900101")


def test_finds_attachments_inside_a_forwarded_message(tmp_path: Path) -> None:
    message = read_all(build_mailbox(tmp_path))["12-forwarded.eml"]
    assert isinstance(message, Message)
    assert [attachment.data for attachment in message.attachments] == [form_pdf("hydrant-900606")]


def test_loose_pdf_is_a_message_without_headers(tmp_path: Path) -> None:
    message = read_all(build_mailbox(tmp_path))["loose-sprinkler-test.pdf"]
    assert isinstance(message, Message)
    assert (message.sender, message.subject, message.message_id) == (None, None, None)
    assert message.attachments[0].name == "loose-sprinkler-test.pdf"


def test_other_files_are_reported_unreadable(tmp_path: Path) -> None:
    item = read_all(build_mailbox(tmp_path))["notes.txt"]
    assert isinstance(item, UnreadableItem)
    assert "not an .eml or .pdf" in item.reason


def test_items_come_in_file_name_order(tmp_path: Path) -> None:
    sources = list(read_all(build_mailbox(tmp_path)))
    assert sources == sorted(sources)


def test_sha256_of_the_whole_file(tmp_path: Path) -> None:
    folder = build_mailbox(tmp_path)
    message = read_all(folder)["07-chit-chat.eml"]
    assert isinstance(message, Message)
    assert len(message.sha256) == 64
    assert message.attachments == ()
