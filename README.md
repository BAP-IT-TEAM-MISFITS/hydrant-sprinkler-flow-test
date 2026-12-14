# HSFT: Hydrant and Sprinkler Flow Testing Report (Redmen)

HSFT is Redadair project 2026-48 for Redmen: it turns the hydrant and sprinkler flow test forms that
technicians fill in on site into filed, checked and graph-ready records, so the Technical Team spends
its time on the verdict instead of on retyping. Compute is code; every decision stays with a named
person. Nothing in this repository sends email, writes to Simpro or Xero, or calls a production system.

## Milestones

The pilot (workflow v0.5-gamma, steps 22 to 25) is the first milestone set. It runs in shadow mode on
synthetic fixtures and on forms the Technical Team exports by hand.

| Milestone | Scope | State |
|---|---|---|
| M1 | Domain models, unit and date parsing, sprinkler flow formula, repository guards | Done, awaiting commit approval |

## Structure

```text
src/hsft/   models, units, parsing, flow
tests/      unit tests and repository guards
docs/       architecture.md
```

## What M1 does

- **Parsing:** reads values such as `12 L/s @ 650 kPa` into L/min and kPa, keeping the raw text.
  A value with no unit, an unknown unit, the wrong kind of unit or two competing values is not
  guessed: it stays unread and gets a flag. Dates are read day-first only (dd-mm-yyyy).
- **Sprinkler flow:** `213.1 x sqrt(inches of mercury)` L/min for a 50 mm annubar. Any other
  annubar size, or none, gives no flow and a blocking flag. A blank reading gives a blank flow.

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
