"""The state machine, persisted as a local JSON ledger (under HSFT_VAR_DIR, never committed).

RECEIVED -> FILED -> CHECKED -> DECIDED_COMPLETE or DECIDED_INCOMPLETE -> (COMPLETE only) PREFILLED

Transitions are explicit and illegal ones raise. Only a recorded decision, with the reviewer's name
and a time in Australia/Sydney, moves an entry out of CHECKED. Entries are keyed by the sha256 of
the attachment (or of the message, when it has no PDF).
"""

import json
import os
import tempfile
from collections.abc import Iterator
from datetime import date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Final, Literal, Self
from zoneinfo import ZoneInfo

from pydantic import AfterValidator, Field, StringConstraints, ValidationError, model_validator

from hsft.checks import CompletenessSuggestion
from hsft.forms import Classification
from hsft.models import SHA256_PATTERN, Flag, Record, Template

SYDNEY: Final = ZoneInfo("Australia/Sydney")
LEDGER_VERSION: Final = 1


class State(StrEnum):
    RECEIVED = "RECEIVED"
    FILED = "FILED"
    CHECKED = "CHECKED"
    DECIDED_COMPLETE = "DECIDED_COMPLETE"
    DECIDED_INCOMPLETE = "DECIDED_INCOMPLETE"
    PREFILLED = "PREFILLED"


TRANSITIONS: Final[dict[State, frozenset[State]]] = {
    State.RECEIVED: frozenset({State.FILED}),
    State.FILED: frozenset({State.CHECKED}),
    State.CHECKED: frozenset({State.DECIDED_COMPLETE, State.DECIDED_INCOMPLETE}),
    State.DECIDED_COMPLETE: frozenset({State.PREFILLED}),
    State.DECIDED_INCOMPLETE: frozenset(),
    State.PREFILLED: frozenset(),
}
DECIDED: Final = frozenset({State.DECIDED_COMPLETE, State.DECIDED_INCOMPLETE, State.PREFILLED})


class IllegalTransitionError(ValueError):
    """A state change the state machine does not allow."""


def to_sydney(at: datetime) -> datetime:
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("timestamps must carry a time zone")
    return at.astimezone(SYDNEY)


SydneyTime = Annotated[datetime, AfterValidator(to_sydney)]


class Transition(Record):
    state: State
    at: SydneyTime


class Decision(Record):
    complete: bool
    reviewer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    at: SydneyTime


class LedgerEntry(Record):
    sha256: str = Field(pattern=SHA256_PATTERN)
    source: str
    attachment: str | None
    message_id: str | None
    classification: Classification
    template: Template | None
    job_number: str | None
    site: str | None = None
    test_date: date | None = None
    filed_name: str | None = None
    state: State
    history: tuple[Transition, ...]
    suggestion: CompletenessSuggestion | None = None
    decision: Decision | None = None
    intake_flags: tuple[Flag, ...] = ()

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.classification is Classification.NOT_A_FLOW_FORM:
            raise ValueError("forms that are not flow forms are not tracked")
        if (self.decision is not None) != (self.state in DECIDED):
            raise ValueError(f"state {self.state} and the recorded decision do not agree")
        if not self.history or self.history[-1].state is not self.state:
            raise ValueError("the last history step must be the current state")
        if self.decision is not None:
            decided = State.DECIDED_COMPLETE if self.decision.complete else State.DECIDED_INCOMPLETE
            if decided not in {step.state for step in self.history}:
                raise ValueError("the decision is not in the history")
        return self


class _LedgerFile(Record):
    version: Literal[1]
    entries: tuple[LedgerEntry, ...]


class Ledger:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._entries: dict[str, LedgerEntry] = {}
        self.changed = False
        if path.exists():
            try:
                stored = _LedgerFile.model_validate_json(path.read_bytes())
            except ValidationError as error:
                raise ValueError(f"invalid ledger {path}: {error}") from error
            self._entries = {entry.sha256: entry for entry in stored.entries}

    def get(self, sha256: str) -> LedgerEntry | None:
        return self._entries.get(sha256)

    def entries(self) -> Iterator[LedgerEntry]:
        return iter(sorted(self._entries.values(), key=lambda entry: entry.sha256))

    def add_received(
        self,
        sha256: str,
        *,
        source: str,
        attachment: str | None,
        message_id: str | None,
        classification: Classification,
        template: Template | None,
        job_number: str | None,
        at: datetime,
        site: str | None = None,
        test_date: date | None = None,
        intake_flags: tuple[Flag, ...] = (),
    ) -> LedgerEntry:
        if sha256 in self._entries:
            raise ValueError(f"{sha256} is already in the ledger")
        entry = LedgerEntry(
            sha256=sha256,
            source=source,
            attachment=attachment,
            message_id=message_id,
            classification=classification,
            template=template,
            job_number=job_number,
            site=site,
            test_date=test_date,
            state=State.RECEIVED,
            history=(Transition(state=State.RECEIVED, at=at),),
            intake_flags=intake_flags,
        )
        return self._store(entry)

    def _store(self, entry: LedgerEntry) -> LedgerEntry:
        self._entries[entry.sha256] = entry
        self.changed = True
        return entry

    def _move(self, sha256: str, target: State, at: datetime, **changes: object) -> LedgerEntry:
        entry = self._entries[sha256]
        if target not in TRANSITIONS[entry.state]:
            raise IllegalTransitionError(f"{entry.state} -> {target} is not allowed")
        history = (*entry.history, Transition(state=target, at=at))
        updated = LedgerEntry.model_validate(
            {**entry.model_dump(), **changes, "state": target, "history": history}
        )
        return self._store(updated)

    def mark_filed(self, sha256: str, filed_name: str, *, at: datetime) -> LedgerEntry:
        return self._move(sha256, State.FILED, at, filed_name=filed_name)

    def mark_checked(
        self, sha256: str, suggestion: CompletenessSuggestion, *, at: datetime
    ) -> LedgerEntry:
        return self._move(sha256, State.CHECKED, at, suggestion=suggestion)

    def record_decision(
        self, sha256: str, *, complete: bool, reviewer: str, at: datetime
    ) -> LedgerEntry:
        """Ian's decision. The only way out of CHECKED."""
        decision = Decision(complete=complete, reviewer=reviewer, at=at)
        target = State.DECIDED_COMPLETE if complete else State.DECIDED_INCOMPLETE
        return self._move(sha256, target, at, decision=decision)

    def mark_prefilled(self, sha256: str, *, at: datetime) -> LedgerEntry:
        entry = self._entries[sha256]
        if entry.decision is None or not entry.decision.complete:
            raise IllegalTransitionError("pre-fill needs a recorded COMPLETE decision")
        return self._move(sha256, State.PREFILLED, at)

    def save(self) -> None:
        """Write atomically, and only when something changed."""
        if not self.changed:
            return
        data = _LedgerFile(version=LEDGER_VERSION, entries=tuple(self.entries()))
        text = json.dumps(data.model_dump(mode="json"), indent=2, sort_keys=True) + "\n"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
        try:
            with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as file:
                file.write(text)
            os.replace(temporary, self.path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
        self.changed = False
