"""Step 24: the incomplete-form email draft. Local files only: nothing here can send.

Written as an .eml with `X-Unsent: 1` (opens as an unsent draft) and a Markdown preview, into
`<HSFT_OUT_DIR>/drafts/`. Recipients come from configuration and the CEA from the command line;
none is looked up or invented. The draft stays PROVISIONAL until Ian's incomplete decision is
recorded.
"""

from collections.abc import Mapping
from email.message import EmailMessage
from email.utils import getaddresses, parseaddr
from pathlib import Path
from typing import Final, Self

from hsft.checks import CheckResult, CompletenessSuggestion
from hsft.config import HSFT_DRAFT_CC_DEFAULT, HSFT_DRAFT_TO, ConfigError
from hsft.filing import job_token
from hsft.ledger import LedgerEntry, State
from hsft.models import Flag, Record, Severity

DRAFT_FIRST_LINE: Final = "DRAFT - NOT SENT - needs Ian's approval"
PROVISIONAL_LINE: Final = (
    "PROVISIONAL - Ian has not recorded an incomplete decision for this form yet."
)
TO_PLACEHOLDER: Final = f"To: to be added by Ian ({HSFT_DRAFT_TO} is not set)"
CEA_PLACEHOLDER: Final = "Cc: CEA - to be added by Ian"
NO_ITEMS_LINE: Final = "- (Ian to list what is missing)"
SEPARATOR: Final = "-" * 40
DRAFTS_FOLDER: Final = "drafts"


def _valid(address: str) -> bool:
    local, _, domain = address.partition("@")
    return address.count("@") == 1 and bool(local) and "." in domain and " " not in address


def _addresses(text: str) -> tuple[str, ...] | None:
    """Each address as written, or None when any part is not an address."""
    parts = [part.strip() for part in text.split(",") if part.strip()]
    if any(not _valid(parseaddr(part)[1]) for part in parts):
        return None
    return tuple(parts)


def _single_address(text: str) -> str:
    parsed = getaddresses([text])
    if len(parsed) != 1 or not _valid(parsed[0][1]) or "," in text:
        raise ValueError(f"not one email address: {text!r}")
    return text.strip()


class DraftConfig(Record):
    to: tuple[str, ...]
    cc_default: tuple[str, ...]

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> Self:
        values: dict[str, tuple[str, ...]] = {}
        for field, name in (("to", HSFT_DRAFT_TO), ("cc_default", HSFT_DRAFT_CC_DEFAULT)):
            addresses = _addresses(environ.get(name, ""))
            if addresses is None:
                raise ConfigError(
                    f"environment variable {name} holds something that is not an address"
                )
            values[field] = addresses
        return cls(**values)


class Draft(Record):
    file_stem: str
    subject: str
    to: tuple[str, ...]
    cc: tuple[str, ...]
    body: str
    provisional: bool


def _greeting(to: tuple[str, ...]) -> str:
    names = [parseaddr(address)[0].split() for address in to]
    if not names or not all(names):
        return "Hi,"
    first = [parts[0] for parts in names]
    joined = first[0] if len(first) == 1 else ", ".join(first[:-1]) + " and " + first[-1]
    return f"Hi {joined},"


def _item(flag: Flag) -> str:
    line = f"- {flag.message}."
    if flag.observed is not None:
        line += f" Seen: {flag.observed}."
    if flag.rule_id is not None:
        line += f" Rule: {flag.rule_id}"
    return line


def _blocking(result: CheckResult) -> list[Flag]:
    seen: set[tuple[str, str | None, str | None]] = set()
    unique: list[Flag] = []
    for flag in result.flags:
        key = (flag.code, flag.field, flag.observed)
        if flag.severity is Severity.BLOCKING and key not in seen:
            seen.add(key)
            unique.append(flag)
    return unique


def render_draft(
    entry: LedgerEntry, result: CheckResult, config: DraftConfig, cea: str | None
) -> Draft | None:
    """The draft for an incomplete form, or None when the check suggests complete."""
    if entry.state in {State.DECIDED_COMPLETE, State.PREFILLED}:
        raise ValueError("Ian decided this form is complete, so there is no incomplete draft")
    if entry.template is None:
        raise ValueError("only filed flow test forms get a draft")
    decided_incomplete = entry.state is State.DECIDED_INCOMPLETE
    if result.suggestion is CompletenessSuggestion.SUGGEST_COMPLETE and not decided_incomplete:
        return None

    cc = (*config.cc_default, _single_address(cea)) if cea is not None else config.cc_default
    kind = entry.template.kind.value
    job = job_token(entry.job_number)
    when = entry.test_date.isoformat() if entry.test_date else "date unknown"
    subject = f"Flow test form incomplete: job {job}, {kind} test, {when}"
    test_date = f"test date {when}" if entry.test_date else "test date unknown"

    notes = [DRAFT_FIRST_LINE]
    if not decided_incomplete:
        notes.append(PROVISIONAL_LINE)
    if not config.to:
        notes.append(TO_PLACEHOLDER)
    if cea is None:
        notes.append(CEA_PLACEHOLDER)
    items = [_item(flag) for flag in _blocking(result)] or [NO_ITEMS_LINE]
    body = "\n".join(
        [
            *notes,
            SEPARATOR,
            _greeting(config.to),
            "",
            f"The {kind} flow test form for job {job} ({test_date}) can't be processed yet, "
            "because these items need attention:",
            "",
            *items,
            "",
            "Could you please arrange for these to be completed on the form and sent back to the "
            "technical inbox?",
            "",
            "Thanks",
        ]
    )
    stem = (entry.filed_name or entry.sha256[:16]).removesuffix(".pdf")
    return Draft(
        file_stem=f"{stem}-incomplete-draft",
        subject=subject,
        to=config.to,
        cc=cc,
        body=body + "\n",
        provisional=not decided_incomplete,
    )


def write_draft(draft: Draft, out_dir: Path) -> tuple[Path, Path]:
    """Write the .eml and its .md preview, replacing an earlier version of the same draft."""
    folder = out_dir / DRAFTS_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    message = EmailMessage()
    if draft.to:
        message["To"] = ", ".join(draft.to)
    if draft.cc:
        message["Cc"] = ", ".join(draft.cc)
    message["Subject"] = draft.subject
    message["X-Unsent"] = "1"
    message.set_content(draft.body, cte="8bit")
    eml_path = folder / f"{draft.file_stem}.eml"
    eml_path.write_bytes(message.as_bytes())

    preview = "\n".join(
        [
            "# DRAFT - NOT SENT",
            "",
            f"- **To:** {', '.join(draft.to) or 'to be added by Ian'}",
            f"- **Cc:** {', '.join(draft.cc) or 'none'}",
            f"- **Subject:** {draft.subject}",
            f"- **Provisional:** {'yes' if draft.provisional else 'no'}",
            "",
            "```text",
            draft.body.rstrip("\n"),
            "```",
            "",
        ]
    )
    md_path = folder / f"{draft.file_stem}.md"
    md_path.write_text(preview, encoding="utf-8", newline="\n")
    return eml_path, md_path
