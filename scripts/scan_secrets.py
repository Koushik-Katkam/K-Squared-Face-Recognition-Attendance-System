"""Fail-closed repository secret and sensitive file scanner.

Scans Git-tracked files without ever printing matched secret values.
Prints only `<path>:<line> [<rule_id>]` (or `<path> [FORBIDDEN_FILE]`).
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path, PurePosixPath

SECRET_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("PRIVATE_KEY_HEADER", re.compile(r"BEGIN (?:RSA |EC |OPENSSH |DSA |ENCRYPTED )?PRIVATE KEY")),
    ("AWS_ACCESS_KEY", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("STRIPE_OR_CLERK_LIVE_KEY", re.compile(r"\bsk_live_[0-9A-Za-z]{16,}\b")),
    ("STRIPE_OR_CLERK_TEST_KEY", re.compile(r"\bsk_test_[0-9A-Za-z]{16,}\b")),
    ("GITHUB_TOKEN", re.compile(r"\b(?:gh[pousr]_[0-9A-Za-z]{30,}|github_pat_[0-9A-Za-z_]{20,})\b")),
    ("HUGGINGFACE_TOKEN", re.compile(r"\bhf_[0-9A-Za-z]{20,}\b")),
    ("GOOGLE_API_KEY", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("SLACK_TOKEN", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b")),
    (
        "CLOUDINARY_CREDENTIAL_URI",
        re.compile(r"cloudinary://[^\s:'\"<>{}@]+:[^\s:'\"<>{}@]+@[^\s/'\"<>{}]+"),
    ),
    (
        "POSTGRES_CREDENTIAL_URI",
        re.compile(r"postgres(?:ql)?(?:\+[a-z0-9]+)?://[^\s:'\"<>{}@]+:[^\s:'\"<>{}@]+@[^\s/'\"<>{}]+"),
    ),
)

_PLACEHOLDER_MARKERS = (
    "example",
    "placeholder",
    "changeme",
    "your_",
    "your-",
    "<",
    "user:pass",
    "user:password",
    "postgres:postgres",
    "test:test",
    "dummy",
    "synthetic",
    "fake",
    "redacted",
    "xxx",
    "localhost",
    "127.0.0.1",
    "@db:",
    "@pg-primary",
    "@postgres",
    "@host",
)

_EXCLUDED_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".onnx", ".pt", ".woff", ".woff2", ".ttf", ".pdf", ".zip"}
_EXAMPLE_SUFFIXES = (".example", ".example.json", ".example.yml", ".example.yaml")
_URI_RULES = {"CLOUDINARY_CREDENTIAL_URI", "POSTGRES_CREDENTIAL_URI"}
_IGNORE_MARKER = "secret-scan: ignore"


def is_forbidden_tracked_path(rel_path: str) -> bool:
    """Return True if a tracked filename is a sensitive credential/export artifact."""
    norm = PurePosixPath(rel_path.replace("\\", "/"))
    name = norm.name.lower()
    if any(name.endswith(s) for s in _EXAMPLE_SUFFIXES):
        return False
    if name == ".env" or (name.startswith(".env.") and name != ".env.example"):
        return True
    if name in {"google-services.json", "googleservice-info.plist"}:
        return True
    if name.startswith("service-account") and name.endswith(".json"):
        return True
    return norm.suffix.lower() in {".jks", ".keystore", ".p12", ".pfx", ".pem", ".key", ".xlsx", ".xls", ".xlsm", ".xlsb"}


def _is_placeholder_uri(matched_text: str) -> bool:
    low = matched_text.lower()
    return any(m in low for m in _PLACEHOLDER_MARKERS)


def scan_text(rel_path: str, content: str) -> list[tuple[str, int, str]]:
    """Scan decoded file text and return (path, line_no, rule_id) without secret values."""
    norm = PurePosixPath(rel_path.replace("\\", "/"))
    if any(norm.name.lower().endswith(s) for s in _EXAMPLE_SUFFIXES):
        return []
    findings: list[tuple[str, int, str]] = []
    for line_no, line in enumerate(content.splitlines(), start=1):
        if _IGNORE_MARKER in line:
            continue
        for rule_id, pattern in SECRET_RULES:
            match = pattern.search(line)
            if not match:
                continue
            if rule_id in _URI_RULES and _is_placeholder_uri(match.group(0)):
                continue
            findings.append((rel_path, line_no, rule_id))
    return findings


def list_tracked_files(repo_root: Path) -> list[str]:
    out = subprocess.check_output(["git", "-C", str(repo_root), "ls-files", "-z"])
    return [p.decode("utf-8", "surrogateescape") for p in out.split(b"\0") if p]


def scan_repository(repo_root: Path) -> list[str]:
    """Scan all tracked files in repo_root and return formatted non-secret violation lines."""
    violations: list[str] = []
    for rel_path in list_tracked_files(repo_root):
        if is_forbidden_tracked_path(rel_path):
            violations.append(f"{rel_path} [FORBIDDEN_FILE]")
            continue
        norm = PurePosixPath(rel_path.replace("\\", "/"))
        if norm.suffix.lower() in _EXCLUDED_SUFFIXES:
            continue
        # Skip workflow self-reference docs/tests? No — workflows & markdown are scanned too!
        full = repo_root / rel_path
        if not full.is_file():
            continue
        try:
            raw = full.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw[:8192]:
            continue
        text = raw.decode("utf-8", "ignore")
        for path, line_no, rule_id in scan_text(rel_path, text):
            violations.append(f"{path}:{line_no} [{rule_id}]")
    return violations


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    violations = scan_repository(repo_root)
    if violations:
        print(f"ERROR: Found {len(violations)} secret/sensitive-file finding(s):")
        for item in violations:
            print(f"  - {item}")
        return 1
    print("OK: Zero exposed secrets or forbidden tracked files detected.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
