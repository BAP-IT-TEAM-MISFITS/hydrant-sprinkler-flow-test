# HSFT: Hydrant and Sprinkler Flow Testing Report (Redmen)

HSFT is Redadair project 2026-48 for Redmen: it turns the hydrant and sprinkler flow test forms that
technicians fill in on site into filed, checked and graph-ready records, so the Technical Team spends
its time on the verdict instead of on retyping. Compute is code; every decision stays with a named
person. Nothing in this repository sends email, writes to Simpro or Xero, or calls a production system.

## Milestones

The pilot (workflow v0.5-gamma, steps 22 to 25) is the first milestone set. It runs in shadow mode on
synthetic fixtures and on real GoFormz PDFs. For the shadow run, Ian labels sample job numbers in
the Google Sheet "HSFT Pilot - Sample Form Labels (for Ian)", tab "Labels (Ian)", and Macky pulls
those forms from GoFormz (through Mario Garbo) into the drop folder. Ian no longer exports forms
from the technical inbox.

| Milestone | Scope | State |
|---|---|---|
| M1 | Domain models, unit and date parsing, sprinkler flow formula, repository guards | Done |
| M2 | Step 27 pass or fail suggestion and the column-to-curve mapping | Done |
| M3 | Step 23 completeness check: rules as data, blur score, photo subject checker stub | Done |
| M4 | Step 22 intake and filing from a drop folder, JSON ledger and state machine | Done |
| M5 | Reading the whole form PDF into a FlowTest; step 24 incomplete-form draft | Done |
| M6 | Step 25 graphing-sheet pre-fill: JSON payload and CSV paste block | Done |
| M7 | The `hsft` command line; Gemini flag read (off by default) | Done, awaiting commit approval |
| M8 | Gemini photo subject checker behind `HSFT_GEMINI_PHOTO_CHECK` (fake client tests only) | Next |
| Shadow run | GoFormz PDFs Macky pulls by Ian's labelled job numbers, compared with Ian's labels | After M8, once the labelled forms are pulled |
| M9 | Docker | Deferred until after the pilot |

## Structure

```text
src/hsft/   models, units, parsing, flow, verdict, curves, checks, blur, photo_subject,
            config, pdf_text, forms, messages, filing, ledger, intake, extract, drafts, prefill, cli
rules/      hydrant.toml, sprinkler.toml: completeness rules (PROPOSED_UNCONFIRMED)
mappings/   curves.toml: which readings make which supply curve; prefill.toml: where each
            value goes in Ian's graphing workbooks (both PROPOSED_UNCONFIRMED)
fixtures/synthetic/  text specs of synthetic forms and the synthetic mailbox (made-up values)
tests/      unit tests and repository guards
docs/       architecture.md
```

## What it does so far

- **Parsing:** reads values such as `12 L/s @ 650 kPa` into L/min and kPa, keeping the raw text.
  A value with no unit, an unknown unit, the wrong kind of unit, two competing values, or a bare
  number written beside it (`7 20 kpa`, `650-700 kpa`) is not guessed: it stays unread and gets an
  `AMBIGUOUS_VALUE` or other flag. A counted thing with its own word (`640 kPa / 1 hydrant`) is
  not a competing value. Dates are read day-first only (dd-mm-yyyy).
- **Sprinkler flow:** `213.1 x sqrt(inches of mercury)` L/min for a 50 mm annubar. Any other
  annubar size, or none, gives no flow and a blocking flag. A blank reading gives a blank flow.
- **Step 27 suggestion:** compares the form's duty (demand point) with every supply curve that has
  readings. PASS only when the demand is strictly below every tested curve; demand exactly on a
  curve is a fail, flagged `BOUNDARY_EQUAL` (INFO). The margin is the curve pressure minus the
  demand pressure, reported as headroom and never a tolerance, and the lowest margin names the
  governing curve. A curve that stops short of the demand flow, or starts above it, is a fail
  with no margin; curves are never extended. No demand or no tested curve is `NO_DATA`, an
  automatic fail. Every output carries "SUGGESTION ONLY. Ian signs the verdict." and, while the
  mapping is unconfirmed, says so on its first line. On the sprinkler sheet, when Pumps is YES, a
  plain DISCHARGE KPA reading in a row whose pump 1 reading is blank is pump 1's reading, in the
  curve and in pre-fill column E (Ian's workbook for the trial job); a row with both filled stays as
  printed and is flagged. With Pumps NO it stays on the town main, waiting on Ian.
- **Step 23 completeness check:** runs the rules for the form's template and returns
  `SUGGEST_COMPLETE` or `SUGGEST_INCOMPLETE` (incomplete when any blocking flag is raised), every
  flag with its field, rule id and observed value, and the outcome of each rule. Checks: required
  fields, values that could not be read, values below zero, flowing pressure above static unless
  "with pump", numeric bounds, photo count, blur score and photo subject. A threshold nobody has
  set yet, including the unset side of a range with only one bound, is reported with the
  observed value as `THRESHOLD_NOT_SET`, never as a pass. Photo rules on the Sprinkler Flow
  Testing Sheet (no photo section) are `NOT_APPLICABLE`. The photo subject check is a stub that
  reports `UNCHECKED` ("Gemini check disabled") and only runs on photos the blur check did not
  flag. Ian approves complete or incomplete; the check only advises.
- **Step 22 intake and filing:** reads a local drop folder of `.eml` and `.pdf` files (never the
  live inbox, and never writes to the folder). In the shadow run the folder holds the GoFormz PDFs
  Macky pulls by Ian's labelled job numbers; a loose PDF is read as it is. Each PDF attachment,
  including those in forwarded messages, is classified by its printed form title as `HYDRANT`,
  `SPRINKLER`, `NOT_A_FLOW_FORM` or `UNSURE` (titles match across line breaks; the sprinkler sheet
  title matches with or without "Redmen", which GoFormz prints only in the logo image). The title
  decides; the sender and subject patterns only turn "not a form" into `UNSURE`. Unsure items (no
  known title but a flow test mentioned, more than one title, no text layer, unreadable PDF, or a
  flow test email without a PDF) go to a person and are never filed. Flow forms are copied to the
  store as `<job number>-<site slug>-<hydrant|sprinkler>-<yyyy-mm-dd>.pdf`, read from the form's Job
  number, Site and Date labels. When a hydrant report's job number is blank, the job number at the
  start of its GoFormz form name ("900808 - REDMEN HYDRANT ...") is used with the advisory flag
  `JOB_FROM_FORM_NAME` ("job number taken from form name"); it never blocks (decision D38).
  Otherwise a missing or unreadable value becomes `JOB-UNKNOWN`, `SITE-UNKNOWN` or `DATE-UNKNOWN`
  with a flag. The same bytes are never filed twice ("already filed as ..."); a different form under
  a taken name is filed as `-v2` with a flag, never overwritten. A second run changes nothing.
- **Reading a form:** turns a filed PDF into a `FlowTest`. Report values are read next to their
  printed labels (including the GoFormz wordings: the duty label without brackets and "DISADVANTAGE"
  for "disadvantaged") or, on GoFormz layouts, in another font just above and below the label line
  or under the label in its column (printed text under a label, such as YES / NO, is never its
  value). The sprinkler sheet duty is read from the flow box left and the pressure box right of the
  printed "L/M @ KPA"; one blank box leaves the duty unreadable, never filled in. Pumps is read from
  the tick box right of the printed YES or NO; no box ticked is blank and both ticked is a flag. The
  sprinkler sheet readings table is read by column under its printed headings, on one line or
  stacked over several (pressures in kPa and flow in L/M as the headings say); a reading belongs to
  the row whose number is level with it (within 6 points), one between two rows is a flag, and
  printed rows left empty are skipped, with flow from inches of mercury by `hsft.flow` (50 mm
  annubar only today). Photos are rendered from the page; images under 72 points a side (logos), and
  the same image at the same place on more than one page (a GoFormz logo or badge), are left out. On
  the sprinkler test report, text with no label (such as a technician's "PASS") is kept as an
  unlabelled entry and never used. A label, column or value that cannot be read is a flag; nothing
  is guessed.
- **Step 24 draft:** when the check suggests incomplete, writes an unsent email draft (`.eml`
  with `X-Unsent: 1`) and a `.md` preview to `<HSFT_OUT_DIR>/drafts/`. The body starts with
  "DRAFT - NOT SENT - needs Ian's approval", lists each blocking item once (field, what was seen,
  rule), and says PROVISIONAL until Ian records an incomplete decision. To and Cc come from
  `HSFT_DRAFT_TO` and `HSFT_DRAFT_CC_DEFAULT`; the CEA is given per form, otherwise the draft says
  "Cc: CEA - to be added by Ian". The subject carries the job number, kind and date, never the
  site. Nothing is sent.
- **Step 25 pre-fill:** for a form whose complete decision is recorded (refused otherwise),
  writes `<HSFT_OUT_DIR>/prefill/<name>-prefill.json` and a CSV paste block of the readings in the
  column order of Ian's graphing workbook (sprinkler: pasted at A16, flow in L/min; hydrant: Static
  and Flow rows pasted at E11, flow in L/s), plus the header values and demand points to type in.
  The tool never writes into Ian's workbook. Blank source values stay blank and are listed in
  `flags` with the reason (a blank Result is `RESULT_BLANK`); the sheet fields the form has no
  value for are listed in `not_on_form`, and form values the sheet has no column for in
  `not_in_sheet`.
- **Shadow scoring:** `hsft shadow score` compares the tool's suggestions with Ian's labels, read
  from a local CSV export of the tab "Labels (Ian)" (`HSFT_SHADOW_LABELS_CSV`, outside the
  repository). No Google Sheets API and no network. The header row is found by its column names;
  a missing or renamed column stops with an error naming it. Each label is matched by the job
  number in its form name (a run of 5 or more digits) plus its Type; a label with no job number,
  two candidates, an unknown Type or verdict, no form, or more than one form is listed as
  unmatched, never guessed. Ian's Incomplete is compared with the completeness suggestion; his
  Pass or Fail with the step 27 suggestion and, separately, with the completeness suggestion. A
  form with no suggestion (not checked, not filed) is "no suggestion", never agreement. Writes
  `<HSFT_OUT_DIR>/shadow/agreement.csv` (per job and Type, with a blank column for Ian's reason on
  a disagreement) and `agreement.md` (counts, unmatched labels, forms not on the list, duplicate
  rows, Fail or Incomplete with no reason). The ledger is never changed.

## State machine

Each filed form, and each unsure item, has an entry in a local JSON ledger (`ledger.json` in
`HSFT_VAR_DIR`, never committed), keyed by the sha256 of the PDF:

```text
RECEIVED -> FILED -> CHECKED -> DECIDED_COMPLETE   -> PREFILLED
                             -> DECIDED_INCOMPLETE
```

Transitions are explicit and anything else raises. Only Ian's recorded decision, with his name and a
time in Australia/Sydney, moves an entry out of `CHECKED`, and pre-fill needs a recorded complete
decision. Unsure items stay at `RECEIVED`.

## Configuration

Environment variable names only, listed with empty values in `.env.example`. Folders must be
outside the repository working tree.

| Name | Use |
|---|---|
| `HSFT_INBOX_DIR` | Drop folder of `.eml` and `.pdf` files (read only); in the shadow run, the GoFormz PDFs Macky pulls by Ian's labelled job numbers |
| `HSFT_STORE_DIR` | Where filed forms are copied |
| `HSFT_VAR_DIR` | Local state: the JSON ledger |
| `HSFT_OUT_DIR` | Generated output: `drafts/`, `prefill/` and `shadow/` |
| `HSFT_DRAFT_TO` | Comma-separated To addresses of the incomplete-form draft |
| `HSFT_DRAFT_CC_DEFAULT` | Comma-separated Cc addresses always on the draft |
| `HSFT_INTAKE_SENDERS` | Comma-separated substrings of the flow test sender address |
| `HSFT_INTAKE_SUBJECTS` | Comma-separated substrings of the flow test subject |
| `HSFT_GEMINI_PHOTO_CHECK` | `true` turns on the Gemini photo check (M8). Unset or `false` (the default) uses the stub, which checks nothing; until M8, `true` is refused |
| `HSFT_SHADOW_LABELS_CSV` | Shadow run only: the CSV export of the "Labels (Ian)" tab, a file outside the repository |

## Command line

Run from the checkout, with the variables above set (folders outside the repository):

```powershell
uv run hsft intake                 # step 22: file the forms in the drop folder
uv run hsft status                 # every form in the ledger and its state
uv run hsft check <form>           # step 23: completeness flags and suggestion
uv run hsft decide <form> --complete --reviewer Ian     # or --incomplete: Ian's call
uv run hsft draft <form> --cea "Name <name@company>"    # step 24: local draft, never sent
uv run hsft prefill <form>         # step 25: JSON and CSV paste block, plus the step 27 suggestion
uv run hsft rules print            # rule and mapping tables for Ian's review
uv run hsft shadow score           # shadow run: agreement with Ian's labels; records nothing
```

`<form>` is the filed name, or the start of the sha256 (8 or more characters) from `hsft status`.
Errors print `error: ...` and exit with code 1; a missing option exits with code 2. `check` moves a
filed form to `CHECKED` and shows the result again on later runs without changing the state.
`decide` refuses a form that has not been checked or is already decided. `draft` writes nothing
when the check suggests complete, unless Ian decided incomplete. `prefill` refuses a form without a
recorded complete decision, and can be run again after it.

## Rule tables

| File | Content |
|---|---|
| `rules/hydrant.toml` | Completeness rules for the hydrant report |
| `rules/sprinkler.toml` | Completeness rules for the sprinkler sheet and the sprinkler test report |
| `mappings/curves.toml` | Which readings make which supply curve |
| `mappings/prefill.toml` | Where each form value goes in Ian's graphing workbooks (from the headers of his sample workbooks) |

Every rule and section stays `PROPOSED_UNCONFIRMED` until Ian confirms it. Thresholds Ian has not
given are left out of the files (TOML has no null). Open questions are in `OPEN_ITEMS.md`.

## Requirements

- Python 3.12
- [uv](https://docs.astral.sh/uv/) 0.13

## Install

```powershell
uv sync
```

## Test

```powershell
uv run pytest
uv run mypy
uv run ruff check
uv run ruff format --check
```

The test suite blocks every outbound network connection and fails if source code gains a way to send
email or messages, contains something that looks like a key or token, or if a PDF, image or email file
appears outside `fixtures/synthetic/`.
