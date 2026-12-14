# HSFT architecture

## Overview

A Python library (a CLI follows in a later milestone). No frontend, no backend service, no database,
no Redis, no Prisma, no cloud services and no deployment.

## Modules

| Module | Role |
|---|---|
| `hsft.models` | Immutable pydantic records. `FlowTest` is the normalised form record and knows nothing about GoFormz, PDFs or email. Every value is a `Measurement` (canonical value, unit, raw text). `Flag` carries code, severity, field, rule id and observed value. |
| `hsft.units` | Canonical units (flow in L/min, pressure in kPa), the unit spellings the forms use, and presentation rounding (half up, display only). |
| `hsft.parsing` | Reads free-text form values: single flow or pressure values, "flow @ pressure" entries, day-first dates, annubar size, the "with pump" note. Anything unclear keeps its raw text and returns a flag. |
| `hsft.flow` | Sprinkler flow per readings row: 213.1 x sqrt(inches of mercury), 50 mm annubar only. Other or missing sizes return no flow and a blocking flag. |
| `hsft.verdict` | Step 27 suggestion. For each supply curve with readings, the curve pressure at the demand flow is linearly interpolated (never extrapolated); margin = curve pressure minus demand pressure; PASS needs every tested curve at margin 0 or more. Stops-short and starts-above curves fail with no margin. No demand or no tested curve is `NO_DATA`. `render()` always adds the disclaimer line. |
| `hsft.curves` | Loads `mappings/curves.toml` and turns a `FlowTest` into supply curves: sprinkler sheet columns become curves with flow from inches of mercury; report templates give one curve from static pressure at zero flow to the Result point. Reports whether Ian has confirmed the mapping. |
| `hsft.checks` | Step 23 completeness engine. Loads `rules/*.toml` (rule kinds: required, readable, non_negative, range, flowing_not_above_static, min_photos, blur, photo_subject), runs the rules that apply to the form's template, and returns a `CheckResult`: suggestion, flags, per-rule outcome (OK, FLAGGED, NOT_APPLICABLE) and per-photo blur score and subject status. Unset thresholds give `THRESHOLD_NOT_SET`. Subject checks run last, only on photos not flagged blurry. |
| `hsft.blur` | Photo sharpness score: variance of the 4-neighbour Laplacian of the grey-level image (Pillow, numpy). |
| `hsft.photo_subject` | `PhotoSubjectChecker` protocol and `StubSubjectChecker`, which always answers `UNCHECKED` with no network. |

## Data flow (current)

```text
raw form text -> hsft.parsing -> Measurement / FlowAtPressure + flags -> FlowTest
readings row (inches of mercury, annubar size) -> hsft.flow -> flow in L/min + flags
FlowTest + mappings/curves.toml -> hsft.curves -> supply curves -> hsft.verdict -> suggestion
FlowTest + photo bytes + rules/*.toml -> hsft.checks (hsft.blur, PhotoSubjectChecker) -> CheckResult
```

## Configuration files

| File | Content | Status |
|---|---|---|
| `mappings/curves.toml` | Which readings make which supply curve | `PROPOSED_UNCONFIRMED` |
| `rules/hydrant.toml` | Completeness rules, hydrant report | `PROPOSED_UNCONFIRMED` |
| `rules/sprinkler.toml` | Completeness rules, sprinkler sheet and sprinkler test report | `PROPOSED_UNCONFIRMED` |

## Environment configuration

None read yet.

## External services

None. The test suite blocks outbound network connections, and guard tests fail on send-capable
imports, key-like strings, hard-coded Google Cloud regions or project arguments, and PDF, image or
email files outside `fixtures/synthetic/`.
