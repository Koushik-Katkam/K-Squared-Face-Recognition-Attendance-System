#!/usr/bin/env python3
"""
K² FRS — Production PostgreSQL Backup, AES-256-GCM Encryption, and Restoration CLI.
Usage:
    BACKUP_ENCRYPTION_KEY=... DATABASE_URL=postgresql://... python scripts/database_backup_restore.py pg-backup --out backups/prod.k2bak
    BACKUP_ENCRYPTION_KEY=... python scripts/database_backup_restore.py pg-verify --in backups/prod.k2bak
    BACKUP_ENCRYPTION_KEY=... RESTORE_DATABASE_URL=... python scripts/database_backup_restore.py pg-restore --in backups/prod.k2bak
    BACKUP_ENCRYPTION_KEY=... DATABASE_URL=... python scripts/database_backup_restore.py snapshot-backup --out backups/snapshot.json
"""

import argparse
import json
import os
from pathlib import Path
import sys
from sqlalchemy import create_engine, inspect, text

# Ensure backend is on PYTHONPATH
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.core.config import settings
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
    resolved = candidate.resolve() if candidate.is_absolute() else (REPO_ROOT / candidate).resolve()

    if not resolved.is_relative_to(REPO_ROOT):
        raise ValueError(
            f"Path traversal violation: '{user_supplied_path}' resolves outside allowed workspace root: {REPO_ROOT}"
        )

    if allow_create_parent:
        resolved.parent.mkdir(parents=True, exist_ok=True)

    return resolved


def _export_real_sql_tables(db_url: str) -> dict:
    """Exports actual live rows from all tables in the configured SQL database (PostgreSQL or SQLite)."""
    engine = create_engine(db_url)
    insp = inspect(engine)
    tables_data = {}
    with engine.connect() as conn:
        for table_name in insp.get_table_names():
            # Quote identifier safely using dialect preparer
            quoted = engine.dialect.identifier_preparer.quote(table_name)
            result = conn.execute(text(f"SELECT * FROM {quoted}"))
            rows = [dict(row._mapping) for row in result]
            tables_data[table_name] = rows
    return tables_data


def main():
    parser = argparse.ArgumentParser(description="K² FRS Encrypted Database Backup & Restoration CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # Real pg_dump encrypted backup
    pg_backup_parser = subparsers.add_parser("pg-backup", help="Run pg_dump and encrypt with AES-256-GCM")
    pg_backup_parser.add_argument("--out", type=str, default="backups/k2_pg_backup.k2bak")
    pg_backup_parser.add_argument("--db-url", type=str, default=None)
    pg_backup_parser.add_argument("--key", type=str, default=None)

    # Verify pg_dump archive via AES-256-GCM + pg_restore --list
    pg_verify_parser = subparsers.add_parser("pg-verify", help="Decrypt archive and verify pg_restore table of contents")
    pg_verify_parser.add_argument("--in", dest="input_file", type=str, required=True)
    pg_verify_parser.add_argument("--key", type=str, default=None)

    # Restore pg_dump archive into target database
    pg_restore_parser = subparsers.add_parser("pg-restore", help="Decrypt and execute pg_restore into target DB")
    pg_restore_parser.add_argument("--in", dest="input_file", type=str, required=True)
    pg_restore_parser.add_argument("--target-db-url", default=os.getenv("RESTORE_DATABASE_URL"),
                                   help="Empty recovery database (defaults to RESTORE_DATABASE_URL)")
    pg_restore_parser.add_argument("--key", type=str, default=None)
    pg_restore_parser.add_argument("--restore-privileges", action="store_true",
                                   help="Restore archived grants into a database with the same approved role topology")

    # Live SQLAlchemy snapshot export (no hardcoded demo records)
    snap_backup_parser = subparsers.add_parser("snapshot-backup", help="Export live SQL tables and encrypt with AES-256-GCM")
    snap_backup_parser.add_argument("--out", type=str, default="backups/k2_snapshot.json")
    snap_backup_parser.add_argument("--db-url", type=str, default=None)
    snap_backup_parser.add_argument("--key", type=str, default=None)

    snap_verify_parser = subparsers.add_parser("snapshot-verify", help="Verify and decrypt AES-256-GCM SQL snapshot")
    snap_verify_parser.add_argument("--in", dest="input_file", type=str, required=True)
    snap_verify_parser.add_argument("--key", type=str, default=None)

    args = parser.parse_args()
    mgr = DatabaseBackupManager(encryption_key=args.key)

    if args.command == "pg-backup":
        db_url = args.db_url or os.getenv("DATABASE_URL") or settings.DATABASE_URL
        safe_out = _validate_safe_path(args.out, allow_create_parent=True)
        pkg = mgr.create_pg_dump_backup(db_url, safe_out, metadata={"source": "pg_dump"})
        print(f"[OK] AES-256-GCM pg_dump backup created at {safe_out} ({pkg['plaintext_bytes']} raw bytes)")

    elif args.command == "pg-verify":
        safe_in = _validate_safe_path(args.input_file)
        if not safe_in.is_file():
            raise FileNotFoundError(f"Backup archive not found: {safe_in}")
        res = mgr.restore_pg_dump_backup(safe_in, verify_only=True)
        print(f"[PASS] Archive decrypted and verified via pg_restore --list: {res}")

    elif args.command == "pg-restore":
        if not args.target_db_url:
            parser.error("pg-restore requires RESTORE_DATABASE_URL or --target-db-url")
        safe_in = _validate_safe_path(args.input_file)
        if not safe_in.is_file():
            raise FileNotFoundError(f"Backup archive not found: {safe_in}")
        res = mgr.restore_pg_dump_backup(
            safe_in, target_database_url=args.target_db_url, restore_privileges=args.restore_privileges,
        )
        print(f"[PASS] Full PostgreSQL restore completed in {res['duration_ms']} ms")

    elif args.command == "snapshot-backup":
        db_url = args.db_url or os.getenv("DATABASE_URL") or settings.DATABASE_URL
        safe_out = _validate_safe_path(args.out, allow_create_parent=True)
        tables_data = _export_real_sql_tables(db_url)
        pkg = mgr.create_encrypted_backup(tables_data, metadata={"source": "live_sql_export"})
        safe_out.write_text(json.dumps(pkg, indent=2), encoding="utf-8")
        print(f"[OK] Live SQL snapshot encrypted with AES-256-GCM at {safe_out}")
        print(f"     Tables Backed Up: {list(pkg['record_counts'].keys())}")

    elif args.command == "snapshot-verify":
        safe_in = _validate_safe_path(args.input_file)
        if not safe_in.is_file():
            raise FileNotFoundError(f"Snapshot file not found: {safe_in}")
        pkg = json.loads(safe_in.read_text(encoding="utf-8"))
        drill_res = mgr.run_restoration_drill(pkg)
        print(f"[PASS] Snapshot verified in {drill_res['duration_ms']} ms: {drill_res['restored_record_counts']}")


if __name__ == "__main__":
    main()
