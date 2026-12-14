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
