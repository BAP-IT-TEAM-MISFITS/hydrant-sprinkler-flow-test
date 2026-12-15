"""Step 22: intake and filing. Classify each PDF by its printed title, file flow forms by name.

The title text decides. Sender and subject patterns only turn "not a form" into UNSURE. UNSURE goes
to a person and is never filed. The same bytes are never filed twice, and a re-run changes nothing.
"""

from collections import Counter
from datetime import datetime
from enum import StrEnum
from typing import Final

from hsft.config import IntakePatterns
from hsft.filing import FileStore, filed_name, versioned
from hsft.forms import (
    Classification,
    HeaderFields,
    job_from_form_name,
    mentions_flow_test,
    read_header,
    templates_in,
)
from hsft.ledger import Ledger, State
from hsft.messages import Attachment, Message, MessageSource, UnreadableItem
from hsft.models import Flag, Record, Severity, Template
from hsft.parsing import parse_date_au
from hsft.pdf_text import PdfText, PdfUnreadableError, read_pdf_text

FILED_AS_VERSION = "FILED_AS_VERSION"
MAX_VERSIONS: Final = 99


class Action(StrEnum):
    FILED = "FILED"
    ALREADY_FILED = "ALREADY_FILED"
    NEEDS_HUMAN = "NEEDS_HUMAN"
    SKIPPED = "SKIPPED"
    UNSUPPORTED = "UNSUPPORTED"


class IntakeItem(Record):
    source: str
    attachment: str | None
    message_id: str | None
    sha256: str | None
    classification: Classification | None
    template: Template | None
    action: Action
    filed_name: str | None
    reason: str
    flags: tuple[Flag, ...] = ()


class IntakeReport(Record):
    items: tuple[IntakeItem, ...]

    def counts(self) -> dict[Action, int]:
        return dict(Counter(item.action for item in self.items))


class _Form(Record):
    """A PDF classified as a flow test form."""

    template: Template
    text: PdfText


def _classify(
    attachment: Attachment, flow_message: bool
) -> tuple[Classification, str, _Form | None]:
    """(classification, reason, form when it is a flow test form)."""
    try:
        text = read_pdf_text(attachment.data)
    except PdfUnreadableError:
        return Classification.UNSURE, "the PDF could not be read", None
    if not text.has_text:
        return Classification.UNSURE, "the PDF has no text layer (scanned?)", None
    found = templates_in(text.text)
    if len(found) > 1:
        titles = ", ".join(sorted(found))
        return Classification.UNSURE, f"the PDF carries more than one form title ({titles})", None
    if found:
        [template] = found
        kind = Classification(template.kind.value.upper())
        return kind, f"form title of {template}", _Form(template=template, text=text)
    if mentions_flow_test(text.text):
        return Classification.UNSURE, "no known form title, but the PDF mentions a flow test", None
    if flow_message:
        reason = "no known form title, but the sender or subject matches a flow test"
        return Classification.UNSURE, reason, None
    return Classification.NOT_A_FLOW_FORM, "no known form title", None


class _Intake:
    def __init__(self, store: FileStore, ledger: Ledger, at: datetime) -> None:
        self.store = store
        self.ledger = ledger
        self.at = at

    def needs_human(
        self, message: Message, attachment: Attachment | None, sha256: str, reason: str
    ) -> IntakeItem:
        """Recorded at RECEIVED for a person to look at. Never filed."""
        name = attachment.name if attachment else None
        if self.ledger.get(sha256) is None:
            self.ledger.add_received(
                sha256,
                source=message.source,
                attachment=name,
                message_id=message.message_id,
                classification=Classification.UNSURE,
                template=None,
                job_number=None,
                at=self.at,
            )
        return IntakeItem(
            source=message.source,
            attachment=name,
            message_id=message.message_id,
            sha256=sha256,
            classification=Classification.UNSURE,
            template=None,
            action=Action.NEEDS_HUMAN,
            filed_name=None,
            reason=reason,
        )

    def _free_name(self, name: str) -> tuple[str, tuple[Flag, ...]]:
        if not self.store.exists(name):
            return name, ()
        for version in range(2, MAX_VERSIONS + 1):
            candidate = versioned(name, version)
            if not self.store.exists(candidate):
                flag = Flag(
                    code=FILED_AS_VERSION,
                    severity=Severity.ADVISORY,
                    field="filed_name",
                    observed=candidate,
                    message=f"a different form is already filed as {name}; filed as version "
                    f"{version}, nothing overwritten",
                )
                return candidate, (flag,)
        raise FileExistsError(f"too many versions of {name}")

    def _record_filed(
        self,
        message: Message,
        attachment: Attachment,
        classification: Classification,
        form: _Form,
        header: HeaderFields,
        name: str,
        flags: tuple[Flag, ...],
    ) -> None:
        sha256 = attachment.sha256
        if self.ledger.get(sha256) is None:
            test_date, _ = parse_date_au(header.test_date, field="test_date")
            self.ledger.add_received(
                sha256,
                source=message.source,
                attachment=attachment.name,
                message_id=message.message_id,
                classification=classification,
                template=form.template,
                job_number=header.job_number,
                site=header.site,
                test_date=test_date,
                intake_flags=flags,
                at=self.at,
            )
        entry = self.ledger.get(sha256)
        if entry is not None and entry.state is State.RECEIVED:
            self.ledger.mark_filed(sha256, name, at=self.at)

    def file(
        self, message: Message, attachment: Attachment, classification: Classification, form: _Form
    ) -> IntakeItem:
        header = read_header(form.text, form.template)
        job, job_flags = job_from_form_name(form.template, header.job_number, attachment.name)
        if job_flags:
            header = header.model_copy(
                update={"job_number": job, "flags": header.flags + job_flags}
            )
        existing = self.store.find(attachment.sha256)
        flags: tuple[Flag, ...] = ()
        if existing is not None:
            self._record_filed(message, attachment, classification, form, header, existing, flags)
            action, name, reason = Action.ALREADY_FILED, existing, f"already filed as {existing}"
        else:
            base_name, name_flags = filed_name(
                header.job_number, header.site, form.template.kind, header.test_date
            )
            name, version_flags = self._free_name(base_name)
            flags = (*header.flags, *name_flags, *version_flags)
            self.store.put(name, attachment.data)
            self._record_filed(message, attachment, classification, form, header, name, flags)
            action, reason = Action.FILED, f"form title of {form.template}"
        return IntakeItem(
            source=message.source,
            attachment=attachment.name,
            message_id=message.message_id,
            sha256=attachment.sha256,
            classification=classification,
            template=form.template,
            action=action,
            filed_name=name,
            reason=reason,
            flags=flags,
        )


def _skipped(
    message: Message, attachment: Attachment | None, sha256: str, reason: str
) -> IntakeItem:
    return IntakeItem(
        source=message.source,
        attachment=attachment.name if attachment else None,
        message_id=message.message_id,
        sha256=sha256,
        classification=Classification.NOT_A_FLOW_FORM,
        template=None,
        action=Action.SKIPPED,
        filed_name=None,
        reason=reason,
    )


def _unsupported(item: UnreadableItem) -> IntakeItem:
    return IntakeItem(
        source=item.source,
        attachment=None,
        message_id=None,
        sha256=None,
        classification=None,
        template=None,
        action=Action.UNSUPPORTED,
        filed_name=None,
        reason=item.reason,
    )


def run_intake(
    source: MessageSource,
    store: FileStore,
    ledger: Ledger,
    patterns: IntakePatterns,
    *,
    at: datetime,
) -> IntakeReport:
    """Read every item once and file the flow forms. The caller saves the ledger."""
    intake = _Intake(store, ledger, at)
    items: list[IntakeItem] = []
    for message in source.read():
        if isinstance(message, UnreadableItem):
            items.append(_unsupported(message))
            continue
        flow_message = patterns.matches(message.sender, message.subject)
        pdfs = [attachment for attachment in message.attachments if attachment.is_pdf]
        if not pdfs:
            if flow_message:
                reason = "the sender or subject matches a flow test, but there is no PDF attachment"
                items.append(intake.needs_human(message, None, message.sha256, reason))
            else:
                items.append(_skipped(message, None, message.sha256, "no PDF attachment"))
            continue
        for attachment in pdfs:
            classification, reason, form = _classify(attachment, flow_message)
            if form is not None:
                items.append(intake.file(message, attachment, classification, form))
            elif classification is Classification.UNSURE:
                items.append(intake.needs_human(message, attachment, attachment.sha256, reason))
            else:
                items.append(_skipped(message, attachment, attachment.sha256, reason))
    return IntakeReport(items=tuple(items))
