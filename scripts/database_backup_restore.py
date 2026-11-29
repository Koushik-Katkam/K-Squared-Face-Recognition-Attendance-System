#!/usr/bin/env python3
"""
K² FRS — Automated Database Backup, Encryption, and Restoration Drill CLI.
Usage:
    python scripts/database_backup_restore.py backup --out backup.json
    python scripts/database_backup_restore.py verify-drill --in backup.json
    python scripts/database_backup_restore.py pitr-drill --in backup.json --target-ts 1700000000
"""

import argparse
import json
from pathlib import Path
import sys
import time

# Ensure backend is on PYTHONPATH
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.core.database_backup import DatabaseBackupManager


def _validate_safe_path(user_supplied_path: str, allow_create_parent: bool = False) -> Path:
    """
    Sanitizes and resolves CLI path inputs to prevent path traversal vulnerabilities (CWE-22 / SonarCloud S2083).
    Ensures all input and output files strictly reside within the trusted workspace root directory tree.
    """
    if "\0" in user_supplied_path:
        raise ValueError("Null byte injection detected in path argument")

    parts = Path(user_supplied_path).parts
    if ".." in parts:
        raise ValueError(f"Path traversal sequence '..' forbidden in path: {user_supplied_path}")

    candidate = Path(user_supplied_path)
    if candidate.is_absolute():
        resolved = candidate.resolve()
    else:
        resolved = (REPO_ROOT / candidate).resolve()

    if not resolved.is_relative_to(REPO_ROOT):
        raise ValueError(
            f"Path traversal violation: '{user_supplied_path}' resolves outside allowed workspace root: {REPO_ROOT}"
        )

    if allow_create_parent:
        resolved.parent.mkdir(parents=True, exist_ok=True)

    return resolved


def main():
    parser = argparse.ArgumentParser(description="K² FRS Database Backup & DR Drill Engine")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # Backup subcommand
    backup_parser = subparsers.add_parser("backup", help="Create encrypted backup package")
    backup_parser.add_argument("--out", type=str, default="backups/frs_encrypted_backup.json")
    backup_parser.add_argument("--key", type=str, default=None)

    # Verify drill subcommand
    verify_parser = subparsers.add_parser("verify-drill", help="Execute disaster restoration drill")
    verify_parser.add_argument("--in", dest="input_file", type=str, required=True)
    verify_parser.add_argument("--key", type=str, default=None)

    # PITR drill subcommand
    pitr_parser = subparsers.add_parser("pitr-drill", help="Execute Point-In-Time-Recovery drill")
    pitr_parser.add_argument("--in", dest="input_file", type=str, required=True)
    pitr_parser.add_argument("--target-ts", type=float, required=True)
    pitr_parser.add_argument("--key", type=str, default=None)

    args = parser.parse_args()
    mgr = DatabaseBackupManager(encryption_key=args.key)

    if args.command == "backup":
        # Institutional schema demo snapshot
        demo_tables = {
            "students": [
                {"id": "s1", "roll_number": "25567T0001", "name": "A. Ramesh", "created_at_ts": time.time() - 3600},
                {"id": "s2", "roll_number": "25567T0002", "name": "B. Varshini", "created_at_ts": time.time() - 1800},
            ],
            "attendance_records": [
                {"id": "a1", "student_id": "s1", "status": "PRESENT_CONFIRMED", "created_at_ts": time.time() - 1200},
            ],
            "biometric_deletion_records": [],
        }
        pkg = mgr.create_encrypted_backup(demo_tables, metadata={"environment": "production", "dr_tier": "tier_1"})
        safe_out_path = _validate_safe_path(args.out, allow_create_parent=True)
        with open(safe_out_path, "w", encoding="utf-8") as f:
            json.dump(pkg, f, indent=2)
        print(f"[OK] Encrypted backup generated successfully at: {safe_out_path}")
        print(f"     SHA-256 Digest: {pkg['encrypted_sha256']}")
        print(f"     Tables Backed Up: {list(pkg['record_counts'].keys())}")

    elif args.command == "verify-drill":
        safe_in_path = _validate_safe_path(args.input_file)
        if not safe_in_path.is_file():
            raise FileNotFoundError(f"Backup file not found: {safe_in_path}")
        with open(safe_in_path, "r", encoding="utf-8") as f:
            pkg = json.load(f)
        drill_res = mgr.run_restoration_drill(pkg)
        print(f"[PASS] Disaster Recovery Restoration Drill Completed in {drill_res['duration_ms']} ms")
        print(f"       Verified Tables: {drill_res['total_tables_verified']}")
        print(f"       Record Counts: {drill_res['restored_record_counts']}")

    elif args.command == "pitr-drill":
        safe_in_path = _validate_safe_path(args.input_file)
        if not safe_in_path.is_file():
            raise FileNotFoundError(f"Backup file not found: {safe_in_path}")
        with open(safe_in_path, "r", encoding="utf-8") as f:
            pkg = json.load(f)
        drill_res = mgr.run_restoration_drill(pkg, target_timestamp=args.target_ts)
        print(f"[PASS] Point-in-Time Recovery Drill Completed in {drill_res['duration_ms']} ms")
        print(f"       Target Timestamp: {args.target_ts}")
        print(f"       PITR Effective Counts: {drill_res['pitr_effective_counts']}")


if __name__ == "__main__":
    main()
