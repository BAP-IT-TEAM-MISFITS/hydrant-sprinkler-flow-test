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

## Data flow (current)

```text
raw form text -> hsft.parsing -> Measurement / FlowAtPressure + flags -> FlowTest
readings row (inches of mercury, annubar size) -> hsft.flow -> flow in L/min + flags
```

## Environment configuration

None read yet.

## External services

None. The test suite blocks outbound network connections, and guard tests fail on send-capable
imports, key-like strings, hard-coded Google Cloud regions or project arguments, and PDF, image or
email files outside `fixtures/synthetic/`.
