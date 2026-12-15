# HSFT architecture

## Overview

A Python library (a CLI follows in a later milestone). No frontend, no backend service, no database
(state is a local JSON ledger), no Redis, no Prisma, no cloud services and no deployment.

## Modules

| Module | Role |
|---|---|
| `hsft.models` | Immutable pydantic records. `FlowTest` is the normalised form record and knows nothing about GoFormz, PDFs or email. Every value is a `Measurement` (canonical value, unit, raw text). `Flag` carries code, severity, field, rule id and observed value. |
| `hsft.units` | Canonical units (flow in L/min, pressure in kPa), the unit spellings the forms use, and presentation rounding (half up, display only). |
| `hsft.parsing` | Reads free-text form values: single flow or pressure values, "flow @ pressure" entries, day-first dates, annubar size, the "with pump" note. Anything unclear keeps its raw text and returns a flag. |
| `hsft.flow` | Sprinkler flow per readings row: 213.1 x sqrt(inches of mercury), 50 mm annubar only. Other or missing sizes return no flow and a blocking flag. |
| `hsft.verdict` | Step 27 suggestion. For each supply curve with readings, the curve pressure at the demand flow is linearly interpolated (never extrapolated); margin = curve pressure minus demand pressure; PASS needs every tested curve at a margin strictly above 0; demand exactly on a curve fails and is flagged `BOUNDARY_EQUAL` (INFO). The margin is reported headroom, never a tolerance. Stops-short and starts-above curves fail with no margin. No demand or no tested curve is `NO_DATA`. `render()` always adds the disclaimer line. |
| `hsft.curves` | Loads `mappings/curves.toml` and turns a `FlowTest` into supply curves: sprinkler sheet columns become curves with flow from inches of mercury (`place_discharge`: with Pumps YES, a plain DISCHARGE KPA reading in a row whose pump 1 reading is blank is pump 1's; both filled stays as printed, flagged); report templates give one curve from static pressure at zero flow to the Result point. Reports whether Ian has confirmed the mapping. |
| `hsft.checks` | Step 23 completeness engine. Loads `rules/*.toml` (rule kinds: required, readable, non_negative, range, flowing_not_above_static, min_photos, blur, photo_subject), runs the rules that apply to the form's template, and returns a `CheckResult`: suggestion, flags, per-rule outcome (OK, FLAGGED, NOT_APPLICABLE) and per-photo blur score and subject status. Unset thresholds give `THRESHOLD_NOT_SET`, and a range with one bound set flags the unset one by name. Subject checks run last, only on photos not flagged blurry. |
| `hsft.blur` | Photo sharpness score: variance of the 4-neighbour Laplacian of the grey-level image (Pillow, numpy). |
| `hsft.photo_subject` | `PhotoSubjectChecker` protocol, `StubSubjectChecker` (always `UNCHECKED`, no network) and `photo_checker_from_env`, which gives the stub unless `HSFT_GEMINI_PHOTO_CHECK` is true (refused until M8). |
| `hsft.config` | Reads settings from environment variable names: folders, the intake sender and subject patterns and the Gemini flag. Finds the checkout's `rules/` and `mappings/`, and refuses folders inside the repository. |
| `hsft.messages` | `MessageSource` interface and `DirectoryMessageSource`: `.eml` and `.pdf` files from a drop folder, read only, in file name order; attachments of forwarded messages included. |
| `hsft.pdf_text` | The text layer of a PDF as lines of positioned words (pdfplumber). No OCR. Space glyphs printed over a glyph of another font (GoFormz label padding) are dropped, and a change of font ends a word, so a value is never split by its label's padding. Small square outlines are reported as tick boxes, ticked when a drawn stroke inside spans at least half the box. |
| `hsft.forms` | `job_from_form_name` (D38: the leading job number of a GoFormz form name, used only when the hydrant report's job number field is blank); printed form titles and field labels per template (with the GoFormz wordings seen on the trial job: the report duty label without brackets, "disadvantage" for "disadvantaged"); classification words; header values (job number, site, date) read to the right of their label, up to the next known label; when nothing is there, the value in another font than the label is read wrapped just above and below the label line, or under the label in its column (printed label-font text under the label ends the field). A label not found is a flag. |
| `hsft.filing` | Filing name rule and slug, and the `FileStore` interface with `LocalFileStore`, which never overwrites and finds filed copies by sha256. |
| `hsft.ledger` | The state machine and the JSON ledger: explicit transitions, decisions with reviewer and Sydney time, atomic save only when changed. |
| `hsft.intake` | Step 22: classify each PDF, file flow forms (a blank hydrant job number taken from the GoFormz form name with an advisory `JOB_FROM_FORM_NAME` flag, decision D38), record entries, and return an `IntakeReport` (action, reason and flags per item). |
| `hsft.extract` | `FormExtractor` interface and `PdfFormExtractor`: a filed PDF to a `FlowTest`, its flags and photo bytes. Labelled values per template, the sprinkler sheet duty from the flow and pressure boxes either side of the printed "L/M @ KPA", Pumps from the tick box beside the printed YES or NO, the sprinkler sheet table by column under its headings (on one line or stacked over several), each reading in the row whose number is level with it, a reading between rows flagged, photos rendered at 150 dpi (images under 72 pt left out, and the same image at the same place on more than one page), unlabelled text on the sprinkler test report kept as INFO. |
| `hsft.prefill` | Step 25: loads `mappings/prefill.toml` and builds the pre-fill payload for a form with a recorded complete decision: header values, readings in the sheet's column order and units (the plain DISCHARGE KPA placed by `hsft.curves.place_discharge`), demand points, flags for blanks, sheet fields not on the form, form values not in the sheet. Writes JSON and a CSV paste block. Never writes into a workbook. |
| `hsft.shadow` | Shadow run: reads Ian's labels from a local CSV export (header found by its column names, BOM and blank lines handled), takes the job number from the form name, matches on job number plus Type, compares completeness and the step 27 suggestion separately, and writes `shadow/agreement.csv` and `agreement.md`. Standard library `csv`; no network; never changes the ledger. |
| `hsft.cli` | The `hsft` command (Typer): intake, status, check, decide, draft, prefill, rules print, shadow score. Reads settings from the environment, refuses folders inside the repository, finds a form by filed name or sha256 prefix, refuses a filed copy whose hash has changed, and saves the ledger after each state change. |
| `hsft.drafts` | Step 24: renders the incomplete-form draft from a ledger entry and a `CheckResult`, and writes the `.eml` (`X-Unsent: 1`) and `.md` preview. No send path. |

## Data flow (current)

```text
raw form text -> hsft.parsing -> Measurement / FlowAtPressure + flags -> FlowTest
readings row (inches of mercury, annubar size) -> hsft.flow -> flow in L/min + flags
FlowTest + mappings/curves.toml -> hsft.curves -> supply curves -> hsft.verdict -> suggestion
FlowTest + photo bytes + rules/*.toml -> hsft.checks (hsft.blur, PhotoSubjectChecker) -> CheckResult
drop folder -> DirectoryMessageSource -> PDF attachments -> hsft.pdf_text -> hsft.forms (title, header)
  -> hsft.intake -> LocalFileStore (filed copy) + Ledger (RECEIVED / FILED) -> IntakeReport
filed PDF -> hsft.extract (PdfFormExtractor) -> FlowTest + flags + photo bytes -> hsft.checks
ledger entry + CheckResult + DraftConfig + CEA -> hsft.drafts -> out/drafts/*.eml + *.md
ledger entry (complete decision) + extraction + mappings/prefill.toml -> hsft.prefill
  -> out/prefill/*-prefill.json + *-prefill.csv
labels CSV + ledger (read only) + filed PDFs -> hsft.extract + hsft.curves -> hsft.shadow
  -> out/shadow/agreement.csv + agreement.md
hsft (cli) -> each step above, with the ledger saved after every state change
```

## Configuration files

| File | Content | Status |
|---|---|---|
| `mappings/curves.toml` | Which readings make which supply curve | `PROPOSED_UNCONFIRMED` |
| `mappings/prefill.toml` | Pre-fill layout of Ian's graphing workbooks | `PROPOSED_UNCONFIRMED` |
| `rules/hydrant.toml` | Completeness rules, hydrant report | `PROPOSED_UNCONFIRMED` |
| `rules/sprinkler.toml` | Completeness rules, sprinkler sheet and sprinkler test report | `PROPOSED_UNCONFIRMED` |

## Environment configuration

| Name | Read by | Use |
|---|---|---|
| `HSFT_INBOX_DIR` | `hsft.config` | Drop folder (read only) |
| `HSFT_STORE_DIR` | `hsft.config` | Filed copies |
| `HSFT_VAR_DIR` | `hsft.config` | JSON ledger |
| `HSFT_OUT_DIR` | `hsft.config` | Generated output (drafts, pre-fill, shadow report) |
| `HSFT_DRAFT_TO` | `hsft.drafts` | Draft To addresses |
| `HSFT_DRAFT_CC_DEFAULT` | `hsft.drafts` | Draft Cc addresses |
| `HSFT_INTAKE_SENDERS` | `hsft.config` | Sender substrings |
| `HSFT_INTAKE_SUBJECTS` | `hsft.config` | Subject substrings |
| `HSFT_GEMINI_PHOTO_CHECK` | `hsft.config` | Gemini photo check flag, default false |
| `HSFT_SHADOW_LABELS_CSV` | `hsft.cli` | Labels CSV for `hsft shadow score`, outside the repository |

No values are stored in the repository; `.env.example` lists the names with empty values.

## External services

None. The test suite blocks outbound network connections (TCP connects and UDP sends), and guard
tests fail on send-capable imports, key-like strings anywhere in the repository (tests and root docs
included; git-ignored folders and local `.env` files are not read), hard-coded Google Cloud regions
or project arguments, and PDF, image or email files outside `fixtures/synthetic/`.
