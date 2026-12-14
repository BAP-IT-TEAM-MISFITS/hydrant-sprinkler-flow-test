"""Configuration comes from environment variable names only."""

from pathlib import Path

import pytest

from hsft.config import (
    HSFT_INBOX_DIR,
    HSFT_INTAKE_SENDERS,
    HSFT_INTAKE_SUBJECTS,
    ConfigError,
    IntakePatterns,
    directory_from_env,
)
from tests._scan import REPO_ROOT


def test_patterns_from_env_are_comma_separated_and_trimmed() -> None:
    patterns = IntakePatterns.from_env(
        {
            HSFT_INTAKE_SENDERS: " forms@example.com , ,@example.org",
            HSFT_INTAKE_SUBJECTS: "Flow Test",
        }
    )
    assert patterns.senders == ("forms@example.com", "@example.org")
    assert patterns.subjects == ("flow test",)


def test_patterns_match_case_insensitive_substrings() -> None:
    patterns = IntakePatterns(senders=("forms@example.com",), subjects=("flow test",))
    assert patterns.matches("Forms <FORMS@example.com>", None)
    assert patterns.matches(None, "Annual Hydrant FLOW TEST")
    assert not patterns.matches("other@example.com", "Lunch")
    assert not patterns.matches(None, None)


def test_no_patterns_set_matches_nothing() -> None:
    assert not IntakePatterns.from_env({}).matches("forms@example.com", "flow test")


def test_directory_from_env(tmp_path: Path) -> None:
    assert directory_from_env({HSFT_INBOX_DIR: str(tmp_path)}, HSFT_INBOX_DIR) == tmp_path


@pytest.mark.parametrize("environ", [{}, {HSFT_INBOX_DIR: "  "}])
def test_unset_directory_fails_fast(environ: dict[str, str]) -> None:
    with pytest.raises(ConfigError, match=HSFT_INBOX_DIR):
        directory_from_env(environ, HSFT_INBOX_DIR)


def test_env_example_lists_names_with_empty_values() -> None:
    lines = (REPO_ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    entries = [line for line in lines if line and not line.startswith("#")]
    assert entries
    assert all(line.endswith("=") for line in entries)
    names = {line.removesuffix("=") for line in entries}
    assert {HSFT_INBOX_DIR, HSFT_INTAKE_SENDERS, HSFT_INTAKE_SUBJECTS} <= names
