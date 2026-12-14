"""G. State machine and the JSON ledger: explicit transitions, illegal ones raise."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from hsft.checks import CompletenessSuggestion
from hsft.forms import Classification
from hsft.ledger import (
    SYDNEY,
    IllegalTransitionError,
    Ledger,
    State,
)
from hsft.models import Template

SHA = "a" * 64
AT = datetime(2026, 12, 1, 22, 0, tzinfo=UTC)  # 2 Dec 2026 09:00 in Sydney (AEDT)


def received(tmp_path: Path) -> Ledger:
    ledger = Ledger(tmp_path / "var" / "ledger.json")
    ledger.add_received(
        SHA,
        source="01-hydrant.eml",
        attachment="form.pdf",
        message_id="<m@example.com>",
        classification=Classification.HYDRANT,
        template=Template.HYDRANT_REPORT,
        job_number="900101",
        at=AT,
    )
    return ledger


def decided(tmp_path: Path, complete: bool) -> Ledger:
    ledger = received(tmp_path)
    ledger.mark_filed(SHA, "900101-x-hydrant-2026-12-01.pdf", at=AT)
    ledger.mark_checked(SHA, CompletenessSuggestion.SUGGEST_COMPLETE, at=AT)
    ledger.record_decision(SHA, complete=complete, reviewer="Ian", at=AT)
    return ledger


def test_legal_path_to_prefilled(tmp_path: Path) -> None:
    ledger = decided(tmp_path, complete=True)
    ledger.mark_prefilled(SHA, at=AT)
    entry = ledger.get(SHA)
    assert entry is not None
    assert entry.state is State.PREFILLED
    assert [step.state for step in entry.history] == [
        State.RECEIVED,
        State.FILED,
        State.CHECKED,
        State.DECIDED_COMPLETE,
        State.PREFILLED,
    ]
    assert entry.decision is not None
    assert entry.decision.reviewer == "Ian"
    assert entry.suggestion is CompletenessSuggestion.SUGGEST_COMPLETE


def test_decision_time_is_recorded_in_sydney(tmp_path: Path) -> None:
    entry = decided(tmp_path, complete=False).get(SHA)
    assert entry is not None
    assert entry.state is State.DECIDED_INCOMPLETE
    assert entry.decision is not None
    assert entry.decision.at.tzinfo == SYDNEY
    assert entry.decision.at.isoformat() == "2026-12-02T09:00:00+11:00"


def test_naive_timestamps_are_refused(tmp_path: Path) -> None:
    ledger = received(tmp_path)
    with pytest.raises(ValueError, match="time zone"):
        ledger.mark_filed(SHA, "x.pdf", at=datetime(2026, 12, 1, 9, 0))


@pytest.mark.parametrize("reviewer", ["", "   "])
def test_decision_needs_a_reviewer_name(tmp_path: Path, reviewer: str) -> None:
    ledger = received(tmp_path)
    ledger.mark_filed(SHA, "x.pdf", at=AT)
    ledger.mark_checked(SHA, CompletenessSuggestion.SUGGEST_INCOMPLETE, at=AT)
    with pytest.raises(ValueError):
        ledger.record_decision(SHA, complete=True, reviewer=reviewer, at=AT)


def _filed(ledger: Ledger) -> None:
    ledger.mark_filed(SHA, "x.pdf", at=AT)


def _checked(ledger: Ledger) -> None:
    ledger.mark_checked(SHA, CompletenessSuggestion.SUGGEST_COMPLETE, at=AT)


def _complete(ledger: Ledger) -> None:
    ledger.record_decision(SHA, complete=True, reviewer="Ian", at=AT)


def _incomplete(ledger: Ledger) -> None:
    ledger.record_decision(SHA, complete=False, reviewer="Ian", at=AT)


def _prefilled(ledger: Ledger) -> None:
    ledger.mark_prefilled(SHA, at=AT)


STEPS = {
    State.FILED: _filed,
    State.CHECKED: _checked,
    State.DECIDED_COMPLETE: _complete,
    State.DECIDED_INCOMPLETE: _incomplete,
    State.PREFILLED: _prefilled,
}
PATHS = {
    State.RECEIVED: [],
    State.FILED: [State.FILED],
    State.CHECKED: [State.FILED, State.CHECKED],
    State.DECIDED_COMPLETE: [State.FILED, State.CHECKED, State.DECIDED_COMPLETE],
    State.DECIDED_INCOMPLETE: [State.FILED, State.CHECKED, State.DECIDED_INCOMPLETE],
    State.PREFILLED: [State.FILED, State.CHECKED, State.DECIDED_COMPLETE, State.PREFILLED],
}
LEGAL = {
    (State.RECEIVED, State.FILED),
    (State.FILED, State.CHECKED),
    (State.CHECKED, State.DECIDED_COMPLETE),
    (State.CHECKED, State.DECIDED_INCOMPLETE),
    (State.DECIDED_COMPLETE, State.PREFILLED),
}
ILLEGAL = [(start, target) for start in PATHS for target in STEPS if (start, target) not in LEGAL]


@pytest.mark.parametrize(("start", "target"), ILLEGAL)
def test_every_illegal_transition_raises(tmp_path: Path, start: State, target: State) -> None:
    ledger = received(tmp_path)
    for step in PATHS[start]:
        STEPS[step](ledger)
    with pytest.raises(IllegalTransitionError):
        STEPS[target](ledger)
    entry = ledger.get(SHA)
    assert entry is not None
    assert entry.state is start


def test_prefill_refuses_without_a_complete_decision(tmp_path: Path) -> None:
    ledger = decided(tmp_path, complete=False)
    with pytest.raises(IllegalTransitionError, match="COMPLETE decision"):
        ledger.mark_prefilled(SHA, at=AT)


def test_unknown_entry_raises(tmp_path: Path) -> None:
    with pytest.raises(KeyError):
        Ledger(tmp_path / "ledger.json").mark_filed("b" * 64, "x.pdf", at=AT)


def test_adding_an_existing_entry_raises(tmp_path: Path) -> None:
    ledger = received(tmp_path)
    with pytest.raises(ValueError, match="already"):
        ledger.add_received(
            SHA,
            source="x",
            attachment=None,
            message_id=None,
            classification=Classification.UNSURE,
            template=None,
            job_number=None,
            at=AT,
        )


def test_save_and_reload_round_trip(tmp_path: Path) -> None:
    ledger = decided(tmp_path, complete=True)
    assert ledger.changed
    ledger.save()
    assert not ledger.changed
    reloaded = Ledger(tmp_path / "var" / "ledger.json")
    assert reloaded.get(SHA) == ledger.get(SHA)


def test_save_without_changes_leaves_the_file_alone(tmp_path: Path) -> None:
    ledger = received(tmp_path)
    ledger.save()
    path = tmp_path / "var" / "ledger.json"
    before = path.stat().st_mtime_ns
    Ledger(path).save()
    assert path.stat().st_mtime_ns == before


def test_hand_edited_decided_state_without_decision_is_rejected(tmp_path: Path) -> None:
    ledger = received(tmp_path)
    ledger.mark_filed(SHA, "x.pdf", at=AT)
    ledger.save()
    path = tmp_path / "var" / "ledger.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["entries"][0]["state"] = "DECIDED_COMPLETE"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="decision"):
        Ledger(path)
