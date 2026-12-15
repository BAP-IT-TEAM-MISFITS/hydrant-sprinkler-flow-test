"""Configuration from environment variable names only. Names are listed in .env.example."""

from collections.abc import Mapping
from pathlib import Path
from typing import Self

from hsft.models import Record

HSFT_INBOX_DIR = "HSFT_INBOX_DIR"
HSFT_STORE_DIR = "HSFT_STORE_DIR"
HSFT_VAR_DIR = "HSFT_VAR_DIR"
HSFT_OUT_DIR = "HSFT_OUT_DIR"
HSFT_DRAFT_TO = "HSFT_DRAFT_TO"
HSFT_DRAFT_CC_DEFAULT = "HSFT_DRAFT_CC_DEFAULT"
HSFT_INTAKE_SENDERS = "HSFT_INTAKE_SENDERS"
HSFT_INTAKE_SUBJECTS = "HSFT_INTAKE_SUBJECTS"
HSFT_GEMINI_PHOTO_CHECK = "HSFT_GEMINI_PHOTO_CHECK"
HSFT_SHADOW_LABELS_CSV = "HSFT_SHADOW_LABELS_CSV"


class ConfigError(ValueError):
    """A required setting is missing or invalid."""


def _list(environ: Mapping[str, str], name: str) -> tuple[str, ...]:
    parts = (part.strip().lower() for part in environ.get(name, "").split(","))
    return tuple(part for part in parts if part)


class IntakePatterns(Record):
    """Sender and subject patterns of the flow test emails: lower-case substrings."""

    senders: tuple[str, ...]
    subjects: tuple[str, ...]

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> Self:
        return cls(
            senders=_list(environ, HSFT_INTAKE_SENDERS),
            subjects=_list(environ, HSFT_INTAKE_SUBJECTS),
        )

    def matches(self, sender: str | None, subject: str | None) -> bool:
        sender_text, subject_text = (sender or "").lower(), (subject or "").lower()
        return any(pattern in sender_text for pattern in self.senders) or any(
            pattern in subject_text for pattern in self.subjects
        )


def directory_from_env(environ: Mapping[str, str], name: str) -> Path:
    value = environ.get(name, "").strip()
    if not value:
        raise ConfigError(f"environment variable {name} is not set")
    return Path(value)


def project_root() -> Path:
    """The checkout holding rules/ and mappings/. The CLI runs from the checkout (uv run hsft)."""
    root = Path(__file__).resolve().parents[2]
    if not ((root / "rules").is_dir() and (root / "mappings").is_dir()):
        raise ConfigError(
            "rules/ and mappings/ were not found; run hsft from the project checkout (uv run hsft)"
        )
    return root


def outside_repository(path: Path, name: str) -> Path:
    """Forms, state, output and labels hold real data in the shadow run, so never in the repo."""
    resolved = path.resolve()
    if resolved.is_relative_to(project_root()):
        raise ConfigError(f"{name} must be outside the repository working tree")
    return resolved


def gemini_photo_check(environ: Mapping[str, str]) -> bool:
    """Off unless HSFT_GEMINI_PHOTO_CHECK is exactly true (any case). Unset means false."""
    value = environ.get(HSFT_GEMINI_PHOTO_CHECK, "").strip().lower()
    if value in {"", "false"}:
        return False
    if value == "true":
        return True
    raise ConfigError(f"{HSFT_GEMINI_PHOTO_CHECK} must be true or false")
