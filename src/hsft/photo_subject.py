"""Second-pass photo check: is the photo readable and does it show the expected subject?

Advisory only: a checker flags, it never decides. The stub is the default and the only checker
used in tests.
"""

from enum import StrEnum
from typing import Protocol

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
