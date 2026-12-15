"""Filing names and the FileStore. Names never guess; the store never overwrites or deletes.

Name rule: <job number>-<site slug>-<hydrant|sprinkler>-<yyyy-mm-dd>.pdf, with JOB-UNKNOWN,
SITE-UNKNOWN or DATE-UNKNOWN and a flag when a value is missing or unreadable.
"""

import hashlib
import re
import unicodedata
from pathlib import Path
from typing import Final, Protocol

from hsft.models import Flag, FormKind, Severity
from hsft.parsing import parse_date_au

JOB_UNKNOWN: Final = "JOB-UNKNOWN"
SITE_UNKNOWN: Final = "SITE-UNKNOWN"
DATE_UNKNOWN: Final = "DATE-UNKNOWN"
SITE_SLUG_MAX: Final = 60

JOB_NUMBER_MISSING = "JOB_NUMBER_MISSING"
JOB_NUMBER_UNREADABLE = "JOB_NUMBER_UNREADABLE"
SITE_MISSING = "SITE_MISSING"
DATE_MISSING = "DATE_MISSING"

_JOB_NUMBER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,19}$")
_SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.pdf$")


def _flag(code: str, field: str, observed: str, message: str) -> Flag:
    return Flag(
        code=code, severity=Severity.ADVISORY, field=field, observed=observed, message=message
    )


def site_slug(site: str | None) -> str | None:
    """Lower-case letters, digits and hyphens, at most 60 characters, cut at a hyphen."""
    if site is None:
        return None
    ascii_text = unicodedata.normalize("NFKD", site).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")
    if len(slug) > SITE_SLUG_MAX:
        cut = slug[: SITE_SLUG_MAX + 1]
        slug = cut[: cut.rindex("-")] if "-" in cut else slug[:SITE_SLUG_MAX]
    return slug or None


def job_token(job_number: str | None) -> str:
    """The job number as it may appear in a file name or subject line, or JOB-UNKNOWN."""
    job = (job_number or "").strip()
    return job if _JOB_NUMBER.fullmatch(job) else JOB_UNKNOWN


def filed_name(
    job_number: str | None, site: str | None, kind: FormKind, test_date: str | None
) -> tuple[str, tuple[Flag, ...]]:
    flags: list[Flag] = []

    job = (job_number or "").strip()
    if not job:
        job = JOB_UNKNOWN
        flags.append(_flag(JOB_NUMBER_MISSING, "job_number", "(blank)", "Job number is blank"))
    elif job_token(job) == JOB_UNKNOWN:
        flags.append(
            _flag(JOB_NUMBER_UNREADABLE, "job_number", job, "Job number could not be read")
        )
        job = JOB_UNKNOWN

    slug = site_slug(site)
    if slug is None:
        flags.append(_flag(SITE_MISSING, "site", site or "(blank)", "Site is blank"))

    parsed, date_flags = parse_date_au(test_date, field="test_date")
    flags.extend(date_flags)
    if parsed is None and not date_flags:
        flags.append(_flag(DATE_MISSING, "test_date", "(blank)", "Date is blank"))

    date_token = parsed.isoformat() if parsed else DATE_UNKNOWN
    return f"{job}-{slug or SITE_UNKNOWN}-{kind.value}-{date_token}.pdf", tuple(flags)


def versioned(name: str, version: int) -> str:
    return f"{name.removesuffix('.pdf')}-v{version}.pdf"


class FileStore(Protocol):
    def find(self, sha256: str) -> str | None:
        """The name of a filed copy with these bytes, if any."""
        ...

    def exists(self, name: str) -> bool: ...

    def put(self, name: str, data: bytes) -> None:
        """File a copy under a new name. Raises FileExistsError rather than overwrite."""
        ...


class LocalFileStore:
    """A local folder. Pilot stand-in for the company-approved store."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._index: dict[str, str] | None = None

    def _hashes(self) -> dict[str, str]:
        if self._index is None:
            self._index = {}
            if self.root.is_dir():
                for path in sorted(self.root.glob("*.pdf")):
                    self._index.setdefault(hashlib.sha256(path.read_bytes()).hexdigest(), path.name)
        return self._index

    def find(self, sha256: str) -> str | None:
        return self._hashes().get(sha256)

    def exists(self, name: str) -> bool:
        return (self.root / name).exists()

    def put(self, name: str, data: bytes) -> None:
        if not _SAFE_NAME.fullmatch(name):
            raise ValueError(f"unsafe file name {name!r}")
        self.root.mkdir(parents=True, exist_ok=True)
        with (self.root / name).open("xb") as handle:
            handle.write(data)
        self._hashes().setdefault(hashlib.sha256(data).hexdigest(), name)
