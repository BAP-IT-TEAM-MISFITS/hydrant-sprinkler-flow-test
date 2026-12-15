"""Configuration comes from environment variable names only."""

from pathlib import Path

import pytest

from hsft.config import (
    HSFT_GEMINI_PHOTO_CHECK,
    HSFT_INBOX_DIR,
    HSFT_INTAKE_SENDERS,
    HSFT_INTAKE_SUBJECTS,
    HSFT_SHADOW_LABELS_CSV,
    HSFT_VAR_DIR,
    ConfigError,
    IntakePatterns,
    directory_from_env,
    gemini_photo_check,
    outside_repository,
    project_root,
)
from hsft.photo_subject import StubSubjectChecker, photo_checker_from_env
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
    assert {
        HSFT_INBOX_DIR,
        HSFT_INTAKE_SENDERS,
        HSFT_INTAKE_SUBJECTS,
        HSFT_SHADOW_LABELS_CSV,
    } <= names


def test_project_root_holds_rules_and_mappings() -> None:
    root = project_root()
    assert root == REPO_ROOT
    assert (root / "rules").is_dir()
    assert (root / "mappings").is_dir()


def test_folder_inside_the_repository_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="outside the repository"):
        outside_repository(REPO_ROOT / "var", HSFT_VAR_DIR)
    assert outside_repository(tmp_path, HSFT_VAR_DIR) == tmp_path.resolve()


@pytest.mark.parametrize(
    ("value", "enabled"),
    [(None, False), ("", False), ("false", False), (" FALSE ", False), ("true", True)],
)
def test_gemini_photo_check_defaults_to_off(value: str | None, enabled: bool) -> None:
    environ = {} if value is None else {HSFT_GEMINI_PHOTO_CHECK: value}
    assert gemini_photo_check(environ) is enabled


@pytest.mark.parametrize("value", ["yes", "1", "on", "maybe"])
def test_gemini_photo_check_accepts_only_true_or_false(value: str) -> None:
    with pytest.raises(ConfigError, match=HSFT_GEMINI_PHOTO_CHECK):
        gemini_photo_check({HSFT_GEMINI_PHOTO_CHECK: value})


def test_default_config_builds_the_stub_checker() -> None:
    assert isinstance(photo_checker_from_env({}), StubSubjectChecker)


def test_enabled_gemini_check_is_refused_until_it_exists() -> None:
    with pytest.raises(ConfigError, match="M8"):
        photo_checker_from_env({HSFT_GEMINI_PHOTO_CHECK: "true"})
