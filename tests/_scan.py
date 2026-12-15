"""Repository scanners behind the no-send, secrets and privacy guard tests.

Each scanner takes the directory to scan, so the guard tests can prove it catches a planted
violation in a temporary tree before trusting it on the real repository.

Secret patterns (simple regexes, documented here on purpose):

- google_api_key: ``AIza`` followed by 35 key characters
- google_oauth_token: ``ya29.`` followed by 20 or more token characters
- private_key_block: a PEM ``BEGIN ... PRIVATE KEY`` line
- service_account_json: a ``"private_key_id":`` JSON member
- github_token: ``ghp_``, ``gho_``, ``ghu_``, ``ghs_`` or ``ghr_`` plus 36 or more characters
- slack_token: ``xoxa-``, ``xoxb-``, ``xoxp-``, ``xoxr-`` or ``xoxs-`` plus 10 or more characters
- aws_access_key: ``AKIA`` plus 16 upper-case letters or digits
- sk_style_key: ``sk-`` plus 20 or more key characters
- bearer_header: an Authorization header carrying a Bearer value of 16 or more characters
- api_key_env_name: the literal names of raw AI-provider key variables (never used here)
"""

import ast
import re
from collections.abc import Iterable, Iterator
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = REPO_ROOT / "src"
GEMINI_MODULE = SRC_ROOT / "hsft" / "gemini_checker.py"

# Directories that are git-ignored local state or tooling, never part of the repository.
IGNORED_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "var",
        "out",
        "private-fixtures",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "dist",
        "build",
    }
)
# The scanner's own file holds the secret pattern definitions, and some of them match their own
# description. Apart from git-ignored folders and local .env files, it is the one file the
# repository-wide secret scan skips.
SCANNER_FILE = Path("tests") / "_scan.py"

# Imports that would give the package a way to send, fetch or reach another system.
FORBIDDEN_IMPORTS = (
    "smtplib",
    "imaplib",
    "poplib",
    "ftplib",
    "telnetlib",
    "socket",
    "http.client",
    "urllib.request",
    "urllib3",
    "requests",
    "httpx",
    "aiohttp",
    "googleapiclient",
    "gmail",
    "O365",
    "msgraph",
    "exchangelib",
    "slack",
    "slack_sdk",
)
FORBIDDEN_IMPORT_SUBSTRINGS = ("simpro", "xero")

# The one allowed network client, and only inside GEMINI_MODULE.
GOOGLE_IMPORT_PREFIX = "google"

FORBIDDEN_SOURCE_STRINGS = ("sendmail", "send_message", "simprosuite")

SECRET_PATTERNS = {
    "google_api_key": re.compile(r"AIza[0-9A-Za-z_\-]{35}"),
    "google_oauth_token": re.compile(r"ya29\.[0-9A-Za-z_\-]{20,}"),
    "private_key_block": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "service_account_json": re.compile(r"\"private_key_id\"\s*:"),
    "github_token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}"),
    "slack_token": re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"),
    "aws_access_key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "sk_style_key": re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}"),
    "bearer_header": re.compile(
        r"authorization\s*[:=]\s*['\"]?bearer\s+[A-Za-z0-9._\-]{16,}", re.IGNORECASE
    ),
    "api_key_env_name": re.compile(r"\b(?:GEMINI_API_KEY|GOOGLE_API_KEY)\b"),
}

# A Google Cloud region written into code or config, for example a Sydney region name.
CLOUD_REGION_PATTERN = re.compile(
    r"\b(?:africa|asia|australia|europe|me|northamerica|southamerica|us)-[a-z]+\d\b"
)
# Keyword arguments that must never receive a literal string (they come from env vars).
CLOUD_CONFIG_KEYWORDS = frozenset({"project", "location"})

PRIVATE_FILE_SUFFIXES = frozenset(
    {
        ".pdf",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".bmp",
        ".tif",
        ".tiff",
        ".webp",
        ".heic",
        ".eml",
        ".msg",
        ".xls",
        ".xlsx",
        ".xlsm",
        ".docx",
    }
)


def iter_files(root: Path) -> Iterator[Path]:
    """Yield every file under root, skipping ignored directories."""
    if root.is_file():
        yield root
        return
    if not root.is_dir():
        return
    for path in sorted(root.iterdir()):
        if path.is_dir():
            if path.name not in IGNORED_DIRS:
                yield from iter_files(path)
        else:
            yield path


def _python_files(root: Path) -> Iterator[Path]:
    return (path for path in iter_files(root) if path.suffix == ".py")


def _imported_modules(tree: ast.AST) -> Iterator[str]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            yield node.module
            for alias in node.names:
                yield f"{node.module}.{alias.name}"


def _matches_module(name: str, forbidden: str) -> bool:
    return name == forbidden or name.startswith(f"{forbidden}.")


def _is_forbidden_import(name: str) -> bool:
    return any(_matches_module(name, forbidden) for forbidden in FORBIDDEN_IMPORTS) or any(
        part in name.lower() for part in FORBIDDEN_IMPORT_SUBSTRINGS
    )


def find_forbidden_imports(src_root: Path, gemini_module: Path) -> list[str]:
    """Report send-capable or network imports, and any Google import outside the Gemini module."""
    problems: list[str] = []
    for path in _python_files(src_root):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for name in _imported_modules(tree):
            if _is_forbidden_import(name):
                problems.append(f"{path}: imports {name}")
            elif _matches_module(name, GOOGLE_IMPORT_PREFIX) and path != gemini_module:
                problems.append(f"{path}: imports {name} outside the Gemini checker module")
    return problems


def find_forbidden_strings(src_root: Path) -> list[str]:
    """Report send-related or Simpro strings anywhere in Python source."""
    problems: list[str] = []
    for path in _python_files(src_root):
        text = path.read_text(encoding="utf-8").lower()
        problems.extend(
            f"{path}: contains {needle!r}" for needle in FORBIDDEN_SOURCE_STRINGS if needle in text
        )
    return problems


def _read_text(path: Path) -> str:
    return path.read_bytes().decode("utf-8", errors="ignore")


def find_secrets(roots: Iterable[Path]) -> list[str]:
    """Report anything that looks like a key, token or raw AI-provider key variable."""
    problems: list[str] = []
    for root in roots:
        for path in iter_files(root):
            text = _read_text(path)
            problems.extend(
                f"{path}: matches {name}"
                for name, pattern in SECRET_PATTERNS.items()
                if pattern.search(text)
            )
    return problems


def _is_local_env_file(path: Path) -> bool:
    """Local env files (.env, .env.local, ...) are git-ignored and never read; .env.example is."""
    return path.name.startswith(".env") and path.name != ".env.example"


def find_repo_secrets(repo_root: Path) -> list[str]:
    """Secret scan of the whole repository tree: code, tests, fixtures, config and root docs."""
    scanner = repo_root / SCANNER_FILE
    return find_secrets(
        path for path in iter_files(repo_root) if path != scanner and not _is_local_env_file(path)
    )


def find_hardcoded_cloud_config(roots: Iterable[Path]) -> list[str]:
    """Report a Google Cloud region in code or config, or a literal project or location argument."""
    problems: list[str] = []
    for root in roots:
        for path in iter_files(root):
            text = _read_text(path)
            if CLOUD_REGION_PATTERN.search(text):
                problems.append(f"{path}: contains a Google Cloud region name")
            if path.suffix != ".py":
                continue
            for node in ast.walk(ast.parse(text, filename=str(path))):
                if not isinstance(node, ast.Call):
                    continue
                for keyword in node.keywords:
                    if (
                        keyword.arg in CLOUD_CONFIG_KEYWORDS
                        and isinstance(keyword.value, ast.Constant)
                        and isinstance(keyword.value.value, str)
                    ):
                        problems.append(f"{path}: literal {keyword.arg}= argument")
    return problems


def find_private_files(repo_root: Path) -> list[str]:
    """Report PDFs, images, email and office files outside fixtures/synthetic/."""
    allowed = repo_root / "fixtures" / "synthetic"
    return [
        str(path)
        for path in iter_files(repo_root)
        if path.suffix.lower() in PRIVATE_FILE_SUFFIXES and not path.is_relative_to(allowed)
    ]
