# HSFT: notes for AI assistants

## Purpose

Hydrant and Sprinkler Flow Testing Report for Redmen (Redadair project 2026-48). The pilot covers
workflow v0.5-gamma steps 22 to 25: form intake and filing, completeness check, incomplete-form
draft and graphing-sheet pre-fill, plus the step 27 pass or fail suggestion. Compute is code; the
decision stays human. Ian (Technical Team) approves completeness and always signs the verdict.

## Framework and structure

Python 3.12 library, managed with uv (`pyproject.toml`, `uv.lock`). pydantic v2 for records.

```text
src/hsft/
  models.py    domain records: Measurement, FlowAtPressure, Flag, FlowTest, SprinklerRow, ...
  units.py     canonical units (L/min, kPa), unit spellings, presentation rounding
  parsing.py   free-text values, day-first dates, annubar size; unclear values are flagged
  flow.py      sprinkler flow from inches of mercury (50 mm annubar only)
  verdict.py   step 27 suggestion: demand against every tested supply curve, never extended
  curves.py    supply curves from a FlowTest via mappings/curves.toml
  checks.py    step 23 completeness engine; rules loaded from rules/*.toml; flags only
  blur.py      photo sharpness score (variance of the Laplacian, Pillow and numpy)
  photo_subject.py  PhotoSubjectChecker protocol and the default StubSubjectChecker
  config.py    settings from environment variable names (listed in .env.example)
  messages.py  MessageSource interface; DirectoryMessageSource reads a drop folder, read only
  pdf_text.py  PDF text layer as positioned lines (pdfplumber)
  forms.py     form titles, field labels, classification, header values next to labels
  filing.py    filing name rule; FileStore interface and LocalFileStore (never overwrites)
  ledger.py    state machine and JSON ledger (Australia/Sydney times)
  intake.py    step 22: classify, file, record; returns an IntakeReport
  extract.py   FormExtractor; PdfFormExtractor reads a filed PDF into a FlowTest, flags, photos
  drafts.py    step 24: incomplete-form draft as an unsent .eml and a .md preview; never sends
  prefill.py   step 25: pre-fill JSON and CSV paste block via mappings/prefill.toml; no workbook writes
  shadow.py    shadow run: Ian's labels (local CSV) against the tool's suggestions; records nothing
  cli.py       the hsft command (Typer): intake, status, check, decide, draft, prefill, rules print,
               shadow score
rules/
  hydrant.toml, sprinkler.toml  completeness rules, PROPOSED_UNCONFIRMED until Ian confirms
mappings/
  curves.toml  column-to-curve mapping, PROPOSED_UNCONFIRMED until Ian confirms
  prefill.toml workbook layout for the pre-fill, PROPOSED_UNCONFIRMED until Ian confirms
OPEN_ITEMS.md  unconfirmed assumptions and who must answer them
fixtures/synthetic/  text specs only; tests build PDFs and .eml files from them at test time
tests/
  conftest.py  blocks all outbound network access for every test
  _scan.py     repository scanners used by the guard tests
```

Architecture: `docs/architecture.md`.

## Conventions

- Values are exact `Decimal`s in canonical units with their raw text kept; round only in `present()`.
- Never guess: a blank stays blank, an unreadable value keeps its raw text and gets a `Flag`.
- Dates on forms are day-first (dd-mm-yyyy). Never parse month-first.
- Rules, thresholds and mappings Ian has not confirmed are data marked `PROPOSED_UNCONFIRMED`.
- Tests first; `mypy --strict` and ruff clean.

## Run and test

```powershell
uv sync
uv run pytest
uv run mypy
uv run ruff check
uv run ruff format --check
uv run hsft --help    # commands need the HSFT_* folders set, outside the repository
```

## Restrictions

- Nothing sends: no SMTP, Gmail, Graph, Slack or webhook code. A guard test enforces it.
- No Simpro or Xero client, URL or ID. No production systems.
- No secrets, API keys, Google Cloud project IDs or regions in code or config; env var names only.
- No real client data in the repository: synthetic fixtures only, under `fixtures/synthetic/`.
- Licensed standards (AS 2419.1, AS 1851, AS 2118): clause references only, never their text.
- Never commit to `main`; commits, pushes and merges only with Macky's approval.

## Database and deployment

No database: state is a local JSON ledger under `HSFT_VAR_DIR`. No deployment. Docker is milestone
M9, after the pilot.

## Project decisions

- Package `hsft`, distribution `hydrant-sprinkler-flow-test`, repo
  `BAP-IT-TEAM-MISFITS/hydrant-sprinkler-flow-test` (Macky, 14 Dec 2026).
- AI provider, when enabled: Gemini through the company Google Cloud project with Application
  Default Credentials, behind a flag that is off by default (Macky, 14 Dec 2026).
- Only the 50 mm annubar coefficient (213.1) is on record; other sizes give no calculated flow.
- D38: when the hydrant report's job number field is blank, the job number at the start of its
  GoFormz form name is used, with the advisory flag `JOB_FROM_FORM_NAME` ("job number taken from
  form name"); it does not block. Hydrant only, as decided (Macky, 15 Dec 2026).
