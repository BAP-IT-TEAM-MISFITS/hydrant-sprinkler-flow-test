"""The `hsft` command line: steps 22 to 25 and the step 27 suggestion, on local folders only.

Settings come from environment variable names (listed in .env.example). Nothing sends: drafts and
pre-fill payloads are local files for a person to review. Ian's decisions are recorded with
`hsft decide`; the tool never makes them.
"""

import hashlib
import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, NoReturn

import typer

from hsft.checks import CheckResult, RuleSet, check_completeness, load_rules
from hsft.config import (
    HSFT_INBOX_DIR,
    HSFT_OUT_DIR,
    HSFT_SHADOW_LABELS_CSV,
    HSFT_STORE_DIR,
    HSFT_VAR_DIR,
    IntakePatterns,
    directory_from_env,
    outside_repository,
    project_root,
)
from hsft.curves import CurveMapping, load_curve_mapping, suggest_for_flow_test
from hsft.drafts import DraftConfig, render_draft, write_draft
from hsft.extract import Extraction, PdfFormExtractor
from hsft.filing import JOB_UNKNOWN, LocalFileStore, job_token
from hsft.intake import Action, run_intake
from hsft.ledger import Ledger, LedgerEntry, State
from hsft.messages import DirectoryMessageSource
from hsft.models import Flag, Provenance, Template
from hsft.photo_subject import photo_checker_from_env
from hsft.prefill import build_prefill, load_prefill_mapping, write_prefill
from hsft.shadow import ToolForm, counts, read_labels, score, write_shadow_report
from hsft.verdict import Suggestion, render

LEDGER_FILE = "ledger.json"
MIN_SHA_PREFIX = 8
UNCHECKED = frozenset({State.RECEIVED, State.FILED})
FOLDERS = (HSFT_INBOX_DIR, HSFT_STORE_DIR, HSFT_VAR_DIR, HSFT_OUT_DIR)

app = typer.Typer(
    help="HSFT flow test forms: intake, check, decision, draft and pre-fill. Nothing sends.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_enable=False,
    rich_markup_mode=None,
)
rules_app = typer.Typer(help="Completeness rules and mappings.", no_args_is_help=True)
app.add_typer(rules_app, name="rules")
shadow_app = typer.Typer(
    help="Shadow run: compare the tool's suggestions with Ian's labels.", no_args_is_help=True
)
app.add_typer(shadow_app, name="shadow")

Ref = Annotated[str, typer.Argument(help="Filed name, or the start of the sha256 (8+ characters)")]


# --- Plumbing -----------------------------------------------------------------------------------


def _fail(message: str) -> NoReturn:
    typer.echo(f"error: {message}", err=True)
    raise typer.Exit(1)


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except (ValueError, FileNotFoundError) as error:
        _fail(str(error))


def _environ() -> Mapping[str, str]:
    return os.environ


def _folder(name: str) -> Path:
    return outside_repository(directory_from_env(_environ(), name), name)


def _ledger() -> Ledger:
    return Ledger(_folder(HSFT_VAR_DIR) / LEDGER_FILE)


def _now() -> datetime:
    return datetime.now(UTC)


def _find(ledger: Ledger, ref: str) -> LedgerEntry:
    entries = list(ledger.entries())
    for entry in entries:
        if entry.filed_name == ref:
            return entry
    prefix = ref.lower()
    matches = (
        [entry for entry in entries if entry.sha256.startswith(prefix)]
        if len(prefix) >= MIN_SHA_PREFIX
        else []
    )
    if not matches:
        _fail(f"No form matches {ref!r}; see hsft status")
    if len(matches) > 1:
        _fail(f"{ref!r} matches {len(matches)} forms; give more of the sha256")
    return matches[0]


def _extract(entry: LedgerEntry) -> Extraction:
    if entry.filed_name is None or entry.template is None:
        _fail(f"this form is not filed ({entry.classification}); it needs a person to look at it")
    data = (_folder(HSFT_STORE_DIR) / entry.filed_name).read_bytes()
    if hashlib.sha256(data).hexdigest() != entry.sha256:
        raise ValueError(f"{entry.filed_name} has changed since it was filed")
    provenance = Provenance(
        adapter="pdf", message_id=entry.message_id, sha256=entry.sha256, ref=entry.filed_name
    )
    return PdfFormExtractor().extract(data, entry.template, provenance, form_name=entry.attachment)


def _rules(template: Template) -> RuleSet:
    return load_rules(project_root() / "rules" / f"{template.kind.value}.toml")


def _check(entry: LedgerEntry, extraction: Extraction) -> CheckResult:
    assert entry.template is not None
    checker = photo_checker_from_env(_environ())
    return check_completeness(extraction.test, _rules(entry.template), extraction.images, checker)


def _flag_line(flag: Flag) -> str:
    field = f" {flag.field}" if flag.field else ""
    rule = f" (rule {flag.rule_id})" if flag.rule_id else ""
    return f"  [{flag.severity}] {flag.code}{field}: {flag.message}{rule}"


def _echo_flags(title: str, flags: tuple[Flag, ...]) -> None:
    if not flags:
        typer.echo(f"{title}: none")
        return
    typer.echo(f"{title}:")
    for flag in flags:
        typer.echo(_flag_line(flag))


# --- Commands -----------------------------------------------------------------------------------


@app.callback()
def _settings() -> None:
    """Refuse a configured folder inside the repository before any command runs."""
    with _errors():
        for name in FOLDERS:
            if _environ().get(name, "").strip():
                _folder(name)


@app.command()
def intake() -> None:
    """Step 22: read the drop folder, file the flow test forms and record them in the ledger."""
    with _errors():
        ledger = _ledger()
        report = run_intake(
            DirectoryMessageSource(_folder(HSFT_INBOX_DIR)),
            LocalFileStore(_folder(HSFT_STORE_DIR)),
            ledger,
            IntakePatterns.from_env(_environ()),
            at=_now(),
        )
        ledger.save()
    for item in report.items:
        where = f"{item.source} / {item.attachment}" if item.attachment else item.source
        outcome = f" -> {item.filed_name}" if item.filed_name else f": {item.reason}"
        typer.echo(f"{item.action:<15}{where}{outcome}")
        for flag in item.flags:
            typer.echo(_flag_line(flag))
    counts = report.counts()
    if counts:
        totals = (f"{action} {counts[action]}" for action in Action if action in counts)
        typer.echo("Totals: " + ", ".join(totals))
    else:
        typer.echo("Nothing in the drop folder.")


@app.command()
def status() -> None:
    """List every form in the ledger with its state."""
    with _errors():
        entries = list(_ledger().entries())
    if not entries:
        typer.echo("No forms in the ledger.")
        return
    for entry in entries:
        name = entry.filed_name or f"{entry.source} / {entry.attachment or '-'}"
        kind = entry.template or entry.classification
        decided = f"  decided by {entry.decision.reviewer}" if entry.decision else ""
        typer.echo(f"{entry.sha256[:12]}  {entry.state:<19}{kind:<16}{name}{decided}")


@app.command()
def check(ref: Ref) -> None:
    """Step 23: run the completeness rules on a filed form and record the suggestion."""
    with _errors():
        ledger = _ledger()
        entry = _find(ledger, ref)
        extraction = _extract(entry)
        result = _check(entry, extraction)
        if entry.state is State.FILED:
            entry = ledger.mark_checked(entry.sha256, result.suggestion, at=_now())
            ledger.save()
    typer.echo(f"{entry.filed_name}  ({entry.template}, {entry.state})")
    typer.echo(f"Suggestion: {result.suggestion} (advice for Ian, not a decision)")
    _echo_flags("Flags", result.flags)
    _echo_flags("Reading the form", extraction.flags)
    if entry.state is State.CHECKED:
        typer.echo("Record Ian's call with: hsft decide <form> --complete|--incomplete --reviewer")


@app.command()
def decide(
    ref: Ref,
    complete: Annotated[
        bool, typer.Option("--complete/--incomplete", help="Ian's decision on the form")
    ],
    reviewer: Annotated[str, typer.Option(help="Name of the person who decided")],
) -> None:
    """Record Ian's completeness decision, with the reviewer's name and the time."""
    with _errors():
        ledger = _ledger()
        entry = ledger.record_decision(
            _find(ledger, ref).sha256, complete=complete, reviewer=reviewer, at=_now()
        )
        ledger.save()
    assert entry.decision is not None
    typer.echo(
        f"{entry.filed_name}: {entry.state}, by {entry.decision.reviewer} "
        f"at {entry.decision.at.isoformat(timespec='minutes')}"
    )


@app.command()
def draft(
    ref: Ref,
    cea: Annotated[
        str | None, typer.Option(help="CEA address for the Cc, such as 'Name <name@company>'")
    ] = None,
) -> None:
    """Step 24: write the incomplete-form email draft as local files. Nothing is sent."""
    with _errors():
        entry = _find(_ledger(), ref)
        if entry.state in UNCHECKED:
            _fail("check the form first: hsft check <form>")
        result = _check(entry, _extract(entry))
        rendered = render_draft(entry, result, DraftConfig.from_env(_environ()), cea)
        if rendered is None:
            typer.echo(
                "No draft: the check suggests complete. If Ian decides incomplete, record it "
                "with hsft decide and run hsft draft again."
            )
            return
        eml_path, preview_path = write_draft(rendered, _folder(HSFT_OUT_DIR))
    typer.echo(f"Draft: {eml_path}")
    typer.echo(f"Preview: {preview_path}")
    typer.echo("Nothing was sent. Ian reviews the draft and sends it himself.")


@app.command()
def prefill(ref: Ref) -> None:
    """Step 25: write the graph pre-fill payload (JSON and CSV) and show the step 27 suggestion."""
    with _errors():
        ledger = _ledger()
        entry = _find(ledger, ref)
        extraction = _extract(entry)
        payload = build_prefill(
            entry, extraction, load_prefill_mapping(project_root() / "mappings" / "prefill.toml")
        )
        json_path, csv_path = write_prefill(payload, _folder(HSFT_OUT_DIR))
        if entry.state is State.DECIDED_COMPLETE:
            ledger.mark_prefilled(entry.sha256, at=_now())
            ledger.save()
        mapping = load_curve_mapping(project_root() / "mappings" / "curves.toml")
        verdict = suggest_for_flow_test(extraction.test, mapping)
    typer.echo(f"Pre-fill: {json_path}")
    typer.echo(f"Paste the CSV at {payload.paste_at} of the {payload.workbook} sheet: {csv_path}")
    if payload.mapping_status != "CONFIRMED":
        typer.echo(f"Sheet layout {payload.mapping_status}: check it against Ian's workbook.")
    for flag in payload.flags:
        typer.echo(f"  [{flag.code}] {flag.field}: {flag.reason}")
    if not payload.flags:
        typer.echo("Flags: none")
    typer.echo("Step 27 suggestion (Ian signs the verdict):")
    for line in render(verdict):
        typer.echo(f"  {line}")


def _tool_form(entry: LedgerEntry, mapping: CurveMapping) -> ToolForm:
    """The tool's suggestions for one ledger entry, read only. A missing one says why."""
    filed = entry.filed_name is not None and entry.template is not None
    verdict: Suggestion | None = None
    if not filed:
        verdict_note = "not filed"
    else:
        try:
            result = suggest_for_flow_test(_extract(entry).test, mapping)
        except (ValueError, FileNotFoundError) as error:
            verdict_note = f"could not be read: {error}"
        else:
            verdict, verdict_note = result.suggestion, result.reason or ""
    completeness_note = "" if entry.suggestion else "not checked" if filed else "not filed"
    return ToolForm(
        sha256=entry.sha256,
        name=entry.filed_name or f"{entry.source} / {entry.attachment or '-'}",
        classification=entry.classification,
        job_number=entry.job_number if job_token(entry.job_number) != JOB_UNKNOWN else None,
        completeness=entry.suggestion,
        completeness_note=completeness_note,
        verdict=verdict,
        verdict_note=verdict_note,
    )


@shadow_app.command("score")
def shadow_score() -> None:
    """Score the tool against Ian's labels (HSFT_SHADOW_LABELS_CSV). Records nothing."""
    with _errors():
        labels = outside_repository(
            directory_from_env(_environ(), HSFT_SHADOW_LABELS_CSV), HSFT_SHADOW_LABELS_CSV
        )
        sheet = read_labels(labels)
        mapping = load_curve_mapping(project_root() / "mappings" / "curves.toml")
        result = score(sheet, [_tool_form(entry, mapping) for entry in _ledger().entries()])
        csv_path, md_path = write_shadow_report(result, _folder(HSFT_OUT_DIR))
    for name, count in counts(result):
        typer.echo(f"{name}: {count}")
    typer.echo(f"Agreement: {csv_path}")
    typer.echo(f"Summary: {md_path}")
    typer.echo("Nothing was recorded: the ledger is unchanged and no decision was made.")


@rules_app.command("print")
def rules_print() -> None:
    """Print the completeness rules and mapping status as tables for Ian's review."""
    with _errors():
        root = project_root()
        rule_sets = {
            path.relative_to(root).as_posix(): load_rules(path)
            for path in sorted((root / "rules").glob("*.toml"))
        }
        curves = load_curve_mapping(root / "mappings" / "curves.toml")
        prefill_mapping = load_prefill_mapping(root / "mappings" / "prefill.toml")
    shared = {"id", "kind", "field", "label", "severity", "status", "templates"}
    for path, rule_set in rule_sets.items():
        typer.echo(f"## {rule_set.form} rules ({path})")
        typer.echo("")
        typer.echo("| Rule | Applies to | Kind | Label | Field | Setting | Severity | Status |")
        typer.echo("|---|---|---|---|---|---|---|---|")
        for rule in rule_set.rules:
            settings = {key: value for key, value in rule.model_dump().items() if key not in shared}
            setting = ", ".join(
                f"{key}={'not set' if value is None else value}" for key, value in settings.items()
            )
            templates = ", ".join(rule_set.templates_for(rule))
            typer.echo(
                f"| {rule.id} | {templates} | {rule.kind} | {rule.label} | {rule.field} | "
                f"{setting or '-'} | {rule.severity} | {rule.status} |"
            )
        typer.echo("")
    typer.echo("## Mappings")
    typer.echo("")
    typer.echo(f"- mappings/curves.toml sprinkler sheet: {curves.sprinkler_sheet.status}")
    typer.echo(f"- mappings/curves.toml reports: {curves.report.status}")
    typer.echo(f"- mappings/prefill.toml sprinkler: {prefill_mapping.sprinkler.status}")
    typer.echo(f"- mappings/prefill.toml hydrant: {prefill_mapping.hydrant.status}")
