"""Second-pass photo check: is the photo readable and does it show the expected subject?

Advisory only: a checker flags, it never decides. The stub is the default and the only checker
used in tests.
"""

from collections.abc import Mapping
from enum import StrEnum
from typing import Protocol

from hsft.config import HSFT_GEMINI_PHOTO_CHECK, ConfigError, gemini_photo_check
from hsft.models import Record


class SubjectStatus(StrEnum):
    OK = "OK"
    FLAGGED = "FLAGGED"
    UNCHECKED = "UNCHECKED"


class SubjectCheck(Record):
    status: SubjectStatus
    reason: str


class PhotoSubjectChecker(Protocol):
    def check(self, image: bytes, expected_subject: str | None) -> SubjectCheck: ...


class StubSubjectChecker:
    """Checks nothing, deterministically, with no network."""

    def check(self, image: bytes, expected_subject: str | None) -> SubjectCheck:
        return SubjectCheck(status=SubjectStatus.UNCHECKED, reason="Gemini check disabled")


def photo_checker_from_env(environ: Mapping[str, str]) -> PhotoSubjectChecker:
    """The stub unless HSFT_GEMINI_PHOTO_CHECK is true. The Gemini checker arrives in M8."""
    if gemini_photo_check(environ):
        raise ConfigError(
            f"{HSFT_GEMINI_PHOTO_CHECK} is true, but the Gemini photo check is not built yet "
            "(milestone M8); leave it unset or false"
        )
    return StubSubjectChecker()
