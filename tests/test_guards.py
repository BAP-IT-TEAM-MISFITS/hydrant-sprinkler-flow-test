"""Guards: nothing can send, nothing reaches the network, no secrets, no real data in the repo.

Every scanner is first proven against a temporary tree with a planted violation, then run on the
real repository, where it must find nothing.
"""

import importlib
import pkgutil
import socket
import sys
from pathlib import Path

import pytest

import hsft
from tests import _scan
from tests._network import NetworkBlockedError

# Planted values are assembled at runtime so this file never holds a key-shaped literal.
FAKE_GOOGLE_KEY = "AI" + "za" + "x" * 35
FAKE_RAW_KEY_NAME = "GEMINI" + "_API_KEY"
FAKE_REGION = "australia" + "-southeast1"


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# --- H. No-send guard -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "source",
    [
        "import smtplib\n",
        "import imaplib\n",
        "import requests\n",
        "import httpx\n",
        "import urllib.request\n",
        "from urllib import request\n",
        "from slack_sdk import WebClient\n",
        "import msgraph\n",
        "from googleapiclient.discovery import build\n",
        "import simpro_client\n",
    ],
)
def test_import_scanner_catches_send_capable_imports(tmp_path: Path, source: str) -> None:
    _write(tmp_path / "hsft" / "bad.py", source)
    assert _scan.find_forbidden_imports(tmp_path, tmp_path / "hsft" / "gemini_checker.py")


def test_import_scanner_allows_genai_only_in_the_gemini_module(tmp_path: Path) -> None:
    gemini = _write(tmp_path / "hsft" / "gemini_checker.py", "from google import genai\n")
    assert _scan.find_forbidden_imports(tmp_path, gemini) == []
    checks = _write(tmp_path / "hsft" / "checks.py", "from google import genai\n")
    assert _scan.find_forbidden_imports(tmp_path, gemini) == [
        f"{checks}: imports google outside the Gemini checker module",
        f"{checks}: imports google.genai outside the Gemini checker module",
    ]


@pytest.mark.parametrize("needle", ["sendmail", "send_message", "SimproSuite"])
def test_string_scanner_catches_send_strings(tmp_path: Path, needle: str) -> None:
    _write(tmp_path / "hsft" / "bad.py", f"NAME = {needle!r}\n")
    assert _scan.find_forbidden_strings(tmp_path)


def test_source_has_no_send_capable_import() -> None:
    assert _scan.find_forbidden_imports(_scan.SRC_ROOT, _scan.GEMINI_MODULE) == []


def test_source_has_no_send_strings() -> None:
    assert _scan.find_forbidden_strings(_scan.SRC_ROOT) == []


# --- H. Secrets and hard-coded cloud configuration ----------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        f"key = '{FAKE_GOOGLE_KEY}'\n",
        f"import os\nos.environ['{FAKE_RAW_KEY_NAME}']\n",
        "-----BEGIN " + "PRIVATE KEY-----\n",
        '{"private' + '_key_id": "x"}\n',
    ],
)
def test_secret_scanner_catches_planted_secrets(tmp_path: Path, text: str) -> None:
    _write(tmp_path / "planted.py", text)
    assert _scan.find_secrets([tmp_path])


def test_cloud_config_scanner_catches_region_and_literal_project(tmp_path: Path) -> None:
    _write(tmp_path / "region.toml", f'location = "{FAKE_REGION}"\n')
    _write(tmp_path / "client.py", "make(project='some-project')\n")
    assert len(_scan.find_hardcoded_cloud_config([tmp_path])) == 2


@pytest.mark.parametrize("planted", ["README.md", "docs/notes.md", "tests/test_x.py", "uv.lock"])
def test_repo_secret_scan_covers_tests_and_root_docs(tmp_path: Path, planted: str) -> None:
    path = _write(tmp_path / planted, f"key = {FAKE_GOOGLE_KEY}\n")
    assert _scan.find_repo_secrets(tmp_path) == [f"{path}: matches google_api_key"]


def test_repo_secret_scan_skips_only_its_own_patterns_and_local_files(tmp_path: Path) -> None:
    text = f"{FAKE_RAW_KEY_NAME} = {FAKE_GOOGLE_KEY}\n"
    _write(tmp_path / "tests" / "_scan.py", text)
    _write(tmp_path / ".env", text)
    _write(tmp_path / "var" / "ledger.json", text)
    example = _write(tmp_path / ".env.example", text)
    guards = _write(tmp_path / "tests" / "test_guards.py", text)
    found = _scan.find_repo_secrets(tmp_path)
    assert {line.rsplit(": matches ", 1)[0] for line in found} == {str(example), str(guards)}


def _config_roots() -> list[Path]:
    root = _scan.REPO_ROOT
    return [
        root / "src",
        root / "fixtures",
        root / "rules",
        root / "mappings",
        root / ".env.example",
    ]


def test_repo_has_no_secrets() -> None:
    assert _scan.find_repo_secrets(_scan.REPO_ROOT) == []


def test_repo_has_no_hardcoded_cloud_config() -> None:
    assert _scan.find_hardcoded_cloud_config(_config_roots()) == []


# --- I. Privacy guard ---------------------------------------------------------------------------


@pytest.mark.parametrize("planted", ["form.pdf", "tests/form.pdf", "tests/data/photo.JPG"])
def test_private_file_scanner_covers_tests_and_root(tmp_path: Path, planted: str) -> None:
    stray = _write(tmp_path / planted, "real")
    assert _scan.find_private_files(tmp_path) == [str(stray)]


def test_private_file_scanner_catches_stray_files(tmp_path: Path) -> None:
    _write(tmp_path / "fixtures" / "synthetic" / "ok.pdf", "synthetic")
    stray = _write(tmp_path / "docs" / "form.PDF", "real")
    _write(tmp_path / "var" / "ignored.eml", "local state")
    assert _scan.find_private_files(tmp_path) == [str(stray)]


def test_repo_has_no_pdf_image_or_email_outside_synthetic_fixtures() -> None:
    assert _scan.find_private_files(_scan.REPO_ROOT) == []


def test_gitignore_keeps_local_state_and_secrets_out() -> None:
    lines = (_scan.REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    for rule in ("var/", "out/", "private-fixtures/", ".env*"):
        assert rule in lines


# --- J. No-network and no-Gemini guard ----------------------------------------------------------


def test_outbound_connection_is_blocked() -> None:
    with pytest.raises(NetworkBlockedError):
        socket.create_connection(("192.0.2.1", 443), timeout=1)
    with socket.socket() as sock, pytest.raises(NetworkBlockedError):
        sock.connect(("192.0.2.1", 443))


def test_outbound_udp_is_blocked() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        with pytest.raises(NetworkBlockedError):
            sock.sendto(b"x", ("192.0.2.1", 9))
        if hasattr(sock, "sendmsg"):  # not on Windows
            with pytest.raises(NetworkBlockedError):
                sock.sendmsg([b"x"], [], 0, ("192.0.2.1", 9))


def test_core_package_never_loads_genai() -> None:
    for module in pkgutil.walk_packages(hsft.__path__, f"{hsft.__name__}."):
        importlib.import_module(module.name)
    assert "google.genai" not in sys.modules
