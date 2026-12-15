"""Step 24: incomplete-form email draft. Local files only; nothing can send."""

from datetime import UTC, date, datetime
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from pathlib import Path

import pytest

from hsft.checks import CheckResult, CompletenessSuggestion, OutcomeStatus, RuleOutcome
from hsft.config import HSFT_DRAFT_CC_DEFAULT, HSFT_DRAFT_TO, ConfigError
from hsft.drafts import (
    CEA_PLACEHOLDER,
    DRAFT_FIRST_LINE,
    DraftConfig,
    render_draft,
    write_draft,
)
from hsft.forms import Classification
from hsft.ledger import Ledger, LedgerEntry
from hsft.models import Flag, Severity, Template

SHA = "c" * 64
AT = datetime(2026, 12, 1, 22, 0, tzinfo=UTC)
SITE = "12 Example Road, Sampleton"
CONFIG = DraftConfig(
    to=("Alex Example <alex@example.com>", "Sam <sam@example.com>"),
    cc_default=("records@example.com",),
)


def flag(code: str, field: str, severity: Severity, observed: str, rule: str) -> Flag:
    return Flag(
        code=code,
        severity=severity,
        field=field,
        rule_id=rule,
        observed=observed,
        message=f"{field.title()}: required field is blank",
    )


RESULT_BLANK = flag("REQUIRED_BLANK", "report.result", Severity.BLOCKING, "(blank)", "hyd.r.result")
STATIC = Flag(
    code="UNREADABLE_VALUE",
    severity=Severity.BLOCKING,
    field="report.static_pressure",
    rule_id="hyd.readable.static",
    observed="high",
    message="Pressure at hydrant (static): value could not be read",
)
ADVISORY = flag("REQUIRED_BLANK", "testers", Severity.ADVISORY, "(blank)", "hyd.r.testers")


def check(*flags: Flag) -> CheckResult:
    blocking = any(item.severity is Severity.BLOCKING for item in flags)
    return CheckResult(
        template=Template.HYDRANT_REPORT,
        suggestion=(
            CompletenessSuggestion.SUGGEST_INCOMPLETE
            if blocking
            else CompletenessSuggestion.SUGGEST_COMPLETE
        ),
        flags=flags,
        outcomes=(RuleOutcome(rule_id="hyd.r.result", status=OutcomeStatus.FLAGGED),),
        photos=(),
    )


INCOMPLETE = check(RESULT_BLANK, STATIC, RESULT_BLANK, ADVISORY)


def entry(
    tmp_path: Path, decide: bool | None = None, test_date: date | None = date(2026, 12, 1)
) -> LedgerEntry:
    ledger = Ledger(tmp_path / "ledger.json")
    ledger.add_received(
        SHA,
        source="01-hydrant.eml",
        attachment="form.pdf",
        message_id=None,
        classification=Classification.HYDRANT,
        template=Template.HYDRANT_REPORT,
        job_number="900101",
        site=SITE,
        test_date=test_date,
        at=AT,
    )
    ledger.mark_filed(SHA, "900101-12-example-road-sampleton-hydrant-2026-12-01.pdf", at=AT)
    ledger.mark_checked(SHA, CompletenessSuggestion.SUGGEST_INCOMPLETE, at=AT)
    if decide is not None:
        ledger.record_decision(SHA, complete=decide, reviewer="Ian", at=AT)
    result = ledger.get(SHA)
    assert result is not None
    return result


def test_draft_starts_with_the_not_sent_line(tmp_path: Path) -> None:
    draft = render_draft(entry(tmp_path), INCOMPLETE, CONFIG, cea=None)
    assert draft is not None
    assert (
        draft.body.splitlines()[0] == DRAFT_FIRST_LINE == "DRAFT - NOT SENT - needs Ian's approval"
    )


def test_each_blocking_flag_appears_exactly_once(tmp_path: Path) -> None:
    draft = render_draft(entry(tmp_path), INCOMPLETE, CONFIG, cea=None)
    assert draft is not None
    assert draft.body.count("hyd.r.result") == 1
    assert draft.body.count("hyd.readable.static") == 1
    assert "Seen: high" in draft.body
    assert "hyd.r.testers" not in draft.body


def test_subject_has_job_and_kind_but_no_site(tmp_path: Path) -> None:
    draft = render_draft(entry(tmp_path), INCOMPLETE, CONFIG, cea=None)
    assert draft is not None
    assert "900101" in draft.subject
    assert "hydrant" in draft.subject
    for word in ("Example", "Road", "Sampleton"):
        assert word not in draft.subject


def test_test_date_in_the_subject_and_body(tmp_path: Path) -> None:
    draft = render_draft(entry(tmp_path), INCOMPLETE, CONFIG, cea=None)
    assert draft is not None
    assert draft.subject.endswith(", hydrant test, 2026-12-01")
    assert "(test date 2026-12-01)" in draft.body


def test_unknown_test_date_reads_test_date_unknown(tmp_path: Path) -> None:
    draft = render_draft(entry(tmp_path, test_date=None), INCOMPLETE, CONFIG, cea=None)
    assert draft is not None
    assert draft.subject.endswith(", hydrant test, date unknown")
    assert "(test date unknown)" in draft.body
    assert "date date" not in draft.subject + draft.body


def test_provisional_until_ian_decides(tmp_path: Path) -> None:
    provisional = render_draft(entry(tmp_path / "a"), INCOMPLETE, CONFIG, cea=None)
    decided = render_draft(entry(tmp_path / "b", decide=False), INCOMPLETE, CONFIG, cea=None)
    assert provisional is not None
    assert decided is not None
    assert provisional.provisional
    assert "PROVISIONAL" in provisional.body
    assert not decided.provisional
    assert "PROVISIONAL" not in decided.body


def test_recipients_come_from_config_and_greeting_uses_first_names(tmp_path: Path) -> None:
    draft = render_draft(entry(tmp_path), INCOMPLETE, CONFIG, cea=None)
    assert draft is not None
    assert draft.to == CONFIG.to
    assert draft.cc == ("records@example.com",)
    assert "Hi Alex and Sam," in draft.body
    assert CEA_PLACEHOLDER in draft.body
    assert CEA_PLACEHOLDER == "Cc: CEA - to be added by Ian"


def test_cea_from_the_command_line_is_copied(tmp_path: Path) -> None:
    draft = render_draft(entry(tmp_path), INCOMPLETE, CONFIG, cea="cea@example.com")
    assert draft is not None
    assert draft.cc == ("records@example.com", "cea@example.com")
    assert CEA_PLACEHOLDER not in draft.body


@pytest.mark.parametrize("cea", ["not an address", "a@b@c", ""])
def test_invalid_cea_is_refused(tmp_path: Path, cea: str) -> None:
    with pytest.raises(ValueError):
        render_draft(entry(tmp_path), INCOMPLETE, CONFIG, cea=cea)


def test_no_recipients_configured_says_so(tmp_path: Path) -> None:
    draft = render_draft(entry(tmp_path), INCOMPLETE, DraftConfig(to=(), cc_default=()), cea=None)
    assert draft is not None
    assert draft.to == ()
    assert "To: to be added by Ian" in draft.body
    assert "Hi," in draft.body


def test_no_draft_when_the_check_suggests_complete(tmp_path: Path) -> None:
    assert render_draft(entry(tmp_path), check(ADVISORY), CONFIG, cea=None) is None


def test_no_draft_after_a_complete_decision(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="complete"):
        render_draft(entry(tmp_path, decide=True), INCOMPLETE, CONFIG, cea=None)


def test_incomplete_decision_without_blocking_flags_asks_ian_to_list_items(
    tmp_path: Path,
) -> None:
    draft = render_draft(entry(tmp_path, decide=False), check(ADVISORY), CONFIG, cea=None)
    assert draft is not None
    assert "Ian to list what is missing" in draft.body


def test_write_creates_unsent_eml_and_markdown_preview(tmp_path: Path) -> None:
    draft = render_draft(entry(tmp_path), INCOMPLETE, CONFIG, cea="cea@example.com")
    assert draft is not None
    eml_path, md_path = write_draft(draft, tmp_path / "out")
    assert eml_path.parent == tmp_path / "out" / "drafts"
    assert (
        eml_path.name == "900101-12-example-road-sampleton-hydrant-2026-12-01-incomplete-draft.eml"
    )
    message = BytesParser(policy=policy.default).parsebytes(eml_path.read_bytes())
    assert isinstance(message, EmailMessage)
    assert message["X-Unsent"] == "1"
    assert message["Subject"] == draft.subject
    assert "alex@example.com" in str(message["To"])
    assert "cea@example.com" in str(message["Cc"])
    content = message.get_content()
    assert content.splitlines()[0] == DRAFT_FIRST_LINE
    preview = md_path.read_text(encoding="utf-8")
    assert md_path.suffix == ".md"
    assert draft.subject in preview
    assert DRAFT_FIRST_LINE in preview


def test_rewriting_a_draft_replaces_the_files(tmp_path: Path) -> None:
    out = tmp_path / "out"
    first = render_draft(entry(tmp_path / "a"), INCOMPLETE, CONFIG, cea=None)
    second = render_draft(entry(tmp_path / "b", decide=False), INCOMPLETE, CONFIG, cea=None)
    assert first is not None
    assert second is not None
    write_draft(first, out)
    eml_path, _ = write_draft(second, out)
    assert "PROVISIONAL" not in eml_path.read_text(encoding="utf-8")
    assert len(list((out / "drafts").iterdir())) == 2


def test_config_from_env() -> None:
    config = DraftConfig.from_env(
        {HSFT_DRAFT_TO: "A <a@example.com>, b@example.com", HSFT_DRAFT_CC_DEFAULT: ""}
    )
    assert config.to == ("A <a@example.com>", "b@example.com")
    assert config.cc_default == ()


def test_config_rejects_something_that_is_not_an_address() -> None:
    with pytest.raises(ConfigError, match=HSFT_DRAFT_TO):
        DraftConfig.from_env({HSFT_DRAFT_TO: "Stefan"})
