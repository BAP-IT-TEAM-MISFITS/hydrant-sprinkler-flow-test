"""Filing names and the local FileStore: never guess, never overwrite."""

import hashlib
from pathlib import Path

import pytest

from hsft.filing import (
    DATE_MISSING,
    JOB_NUMBER_MISSING,
    JOB_NUMBER_UNREADABLE,
    SITE_MISSING,
    LocalFileStore,
    filed_name,
    site_slug,
    versioned,
)
from hsft.models import FormKind
from hsft.parsing import DATE_UNPARSEABLE


@pytest.mark.parametrize(
    ("site", "slug"),
    [
        ("12 Example Road, Sampleton", "12-example-road-sampleton"),
        ("Unit 4/7 Sample Lane, Exampleton", "unit-4-7-sample-lane-exampleton"),
        ("  Café  Street -- North ", "cafe-street-north"),
        ("!!!", None),
        ("", None),
        (None, None),
    ],
)
def test_site_slug(site: str | None, slug: str | None) -> None:
    assert site_slug(site) == slug


def test_site_slug_is_at_most_60_characters() -> None:
    slug = site_slug("a" * 30 + " " + "b" * 40)
    assert slug == "a" * 30
    assert len(site_slug("x" * 100) or "") == 60


def test_name_from_complete_header() -> None:
    name, flags = filed_name("900101", "12 Example Road, Sampleton", FormKind.HYDRANT, "01-12-2026")
    assert name == "900101-12-example-road-sampleton-hydrant-2026-12-01.pdf"
    assert flags == ()


def test_missing_values_use_literal_tokens_and_flag() -> None:
    name, flags = filed_name(None, None, FormKind.SPRINKLER, None)
    assert name == "JOB-UNKNOWN-SITE-UNKNOWN-sprinkler-DATE-UNKNOWN.pdf"
    assert {flag.code for flag in flags} == {JOB_NUMBER_MISSING, SITE_MISSING, DATE_MISSING}


def test_unreadable_job_number_and_date_are_flagged_with_raw_text() -> None:
    name, flags = filed_name("90/01 01", "1 Test St", FormKind.HYDRANT, "12-31-2026")
    assert name == "JOB-UNKNOWN-1-test-st-hydrant-DATE-UNKNOWN.pdf"
    observed = {flag.code: flag.observed for flag in flags}
    assert observed == {JOB_NUMBER_UNREADABLE: "90/01 01", DATE_UNPARSEABLE: "12-31-2026"}


def test_versioned_name() -> None:
    assert versioned("900101-x-hydrant-2026-12-01.pdf", 2) == "900101-x-hydrant-2026-12-01-v2.pdf"


def test_store_puts_finds_and_never_overwrites(tmp_path: Path) -> None:
    store = LocalFileStore(tmp_path / "store")
    data = b"%PDF-1.4 first"
    store.put("a.pdf", data)
    assert (tmp_path / "store" / "a.pdf").read_bytes() == data
    assert store.find(hashlib.sha256(data).hexdigest()) == "a.pdf"
    assert store.find("0" * 64) is None
    assert store.exists("a.pdf")
    with pytest.raises(FileExistsError):
        store.put("a.pdf", b"%PDF-1.4 second")
    assert (tmp_path / "store" / "a.pdf").read_bytes() == data


def test_store_finds_files_filed_by_an_earlier_run(tmp_path: Path) -> None:
    (tmp_path / "old.pdf").write_bytes(b"%PDF old")
    store = LocalFileStore(tmp_path)
    assert store.find(hashlib.sha256(b"%PDF old").hexdigest()) == "old.pdf"


@pytest.mark.parametrize("name", ["../escape.pdf", "sub/a.pdf", "", "a.txt"])
def test_store_refuses_unsafe_names(tmp_path: Path, name: str) -> None:
    with pytest.raises(ValueError):
        LocalFileStore(tmp_path).put(name, b"%PDF")
