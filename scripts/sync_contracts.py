#!/usr/bin/env python3
"""
K² FRS — Canonical Domain Contract Sync & Parity Verifier.
Keeps packages/contracts/lib/domain_contracts.dart in byte parity with
apps/teacher_mobile/lib/data/models/domain_contracts.dart and checks wire enum parity
across Python, TypeScript, and Dart.
"""

import argparse
import hashlib
from pathlib import Path
import re
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
PKG_DART = REPO_ROOT / "packages" / "contracts" / "lib" / "domain_contracts.dart"
MOB_DART = REPO_ROOT / "apps" / "teacher_mobile" / "lib" / "data" / "models" / "domain_contracts.dart"
PKG_TS = REPO_ROOT / "packages" / "contracts" / "src" / "domain_contracts.ts"


def sha256_bytes(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_parity() -> list[str]:
    errors: list[str] = []
    if not PKG_DART.is_file() or not MOB_DART.is_file():
        errors.append("Missing Dart contract files.")
        return errors

    pkg_hash = sha256_bytes(PKG_DART)
    mob_hash = sha256_bytes(MOB_DART)
    if pkg_hash != mob_hash:
        errors.append(f"Dart contract SHA-256 mismatch: packages={pkg_hash[:12]} mobile={mob_hash[:12]}")

    ts_text = PKG_TS.read_text(encoding="utf-8")
    dart_text = MOB_DART.read_text(encoding="utf-8")

    # Verify UserRole wire enums exist across both TS & Python backend enums
    sys.path.insert(0, str(REPO_ROOT / "backend"))
    from app.domain.enums import UserRole as PyUserRole, SessionState as PySessionState

    for role in PyUserRole:
        if f'"{role.value}"' not in ts_text:
            errors.append(f"TypeScript UserRole missing enum value {role.value}")

    for s in PySessionState:
        if f'"{s.value}"' not in ts_text:
            errors.append(f"TypeScript SessionState missing enum value {s.value}")
        if f"'{s.value}'" not in dart_text:
            errors.append(f"Dart SessionState missing wire mapping '{s.value}'")

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify or synchronize K2 FRS contracts.")
    parser.add_argument("--check", action="store_true", help="Verify parity only without copying")
    args = parser.parse_args()

    if not args.check:
        PKG_DART.write_bytes(MOB_DART.read_bytes())

    errors = check_parity()
    if errors:
        for e in errors:
            print(f"[FAIL] {e}", file=sys.stderr)
        return 1
    print(f"[OK] Contract parity verified (SHA-256={sha256_bytes(PKG_DART)[:12]}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
