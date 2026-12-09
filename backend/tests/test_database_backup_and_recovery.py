"""
K² FRS — Database Backup, AES-256-GCM Encryption & PostgreSQL Tooling Tests.
Verifies genuine AES-256-GCM authenticated encryption, mandatory encryption key enforcement
(fail-closed, zero hardcoded keys), tamper detection, and pg_dump invocation boundaries.
"""

import copy
from pathlib import Path
from unittest.mock import patch, MagicMock
import pytest

from app.core.database_backup import DatabaseBackupManager


def test_backup_requires_mandatory_encryption_key(monkeypatch):
    monkeypatch.delenv("BACKUP_ENCRYPTION_KEY", raising=False)
    with pytest.raises(ValueError, match="BACKUP_ENCRYPTION_KEY is required"):
        DatabaseBackupManager()

    with pytest.raises(ValueError, match="at least 16 characters"):
        DatabaseBackupManager(encryption_key="too-short")


def test_snapshot_aes256_gcm_roundtrip_and_tamper_detection():
    mgr = DatabaseBackupManager(encryption_key="test-strong-secret-key-256bit!!")

    tables = {
        "students": [
            {"id": "1", "name": "Student A", "roll_number": "25567T0001", "created_at_ts": 1000.0},
            {"id": "2", "name": "Student B", "roll_number": "25567T0002", "created_at_ts": 2000.0},
        ],
        "attendance_records": [
            {"id": "att1", "session_id": "sess1", "status": "PRESENT_CONFIRMED", "created_at_ts": 1500.0},
        ],
    }

    pkg = mgr.create_encrypted_backup(tables, metadata={"cluster": "test-local"})
    assert pkg["format"] == "K2_ENCRYPTED_SNAPSHOT_AES256GCM_V2"
    assert pkg["cipher"] == "AES-256-GCM"
    assert pkg["kdf"] == "HKDF-SHA256"
    assert "salt_b64" in pkg
    assert "nonce_b64" in pkg
    assert "ciphertext_b64" in pkg

    drill = mgr.run_restoration_drill(pkg)
    assert drill["status"] == "SNAPSHOT_DRILL_PASSED"
    assert drill["integrity_verified"] is True
    assert drill["restored_record_counts"]["students"] == 2

    # Wrong key fails GCM authentication tag
    wrong_mgr = DatabaseBackupManager(encryption_key="another-completely-wrong-secret!!")
    with pytest.raises(PermissionError, match="AES-256-GCM authentication tag verification failed"):
        wrong_mgr.verify_and_decrypt_backup(pkg)

    # Ciphertext tampering fails checksum / GCM tag
    tampered = copy.deepcopy(pkg)
    raw = list(tampered["ciphertext_b64"])
    raw[5] = "A" if raw[5] != "A" else "B"
    tampered["ciphertext_b64"] = "".join(raw)
    with pytest.raises((ValueError, PermissionError)):
        mgr.verify_and_decrypt_backup(tampered)


def test_pg_dump_and_pg_restore_aes256_gcm_workflow(tmp_path: Path):
    mgr = DatabaseBackupManager(encryption_key="prod-pg-backup-key-strong-enough")
    archive_path = tmp_path / "test_backup.k2bak"

    def fake_subprocess_run(cmd, capture_output=True, text=True, check=False, **kwargs):
        if "pg_dump" in cmd[0]:
            file_idx = cmd.index("--file") + 1
            out_file = Path(cmd[file_idx])
            out_file.write_bytes(b"PGDMP-MOCK-BINARY-ARCHIVE-DATA")
            assert kwargs.get("env", {}).get("PGDATABASE") == "k2"
            return MagicMock(returncode=0, stdout="", stderr="")
        if "psql" in cmd[0]:
            nonempty = kwargs["env"]["PGDATABASE"] == "k2"
            return MagicMock(returncode=0, stdout="t" if nonempty else "f", stderr="")
        if "pg_restore" in cmd[0]:
            if "--list" in cmd:
                return MagicMock(returncode=0, stdout="; Archive created\n1; 1234 TABLE students\n", stderr="")
            assert "--clean" not in cmd and "--single-transaction" in cmd and "--no-acl" in cmd
            assert kwargs.get("env", {}).get("PGDATABASE") == "k2_restore"
            return MagicMock(returncode=0, stdout="", stderr="")
        return MagicMock(returncode=1, stdout="", stderr="unexpected")

    with patch("app.core.database_backup.shutil.which", side_effect=lambda x: f"/usr/bin/{x}"), \
         patch("app.core.database_backup.subprocess.run", side_effect=fake_subprocess_run):
        pkg = mgr.create_pg_dump_backup("postgresql+psycopg2://user:pass@localhost:5432/k2", archive_path)
        assert pkg["format"] == "K2_PG_DUMP_AES256GCM_V2"
        assert pkg["cipher"] == "AES-256-GCM"
        assert archive_path.is_file()

        verify_res = mgr.restore_pg_dump_backup(archive_path, verify_only=True)
        assert verify_res["status"] == "ARCHIVE_VERIFIED"
        assert verify_res["toc_entry_count"] == 1

        for unsafe_database in ("k2", "postgres", "template0", "template1"):
            with pytest.raises(ValueError, match="empty application database"):
                mgr.restore_pg_dump_backup(archive_path, f"postgresql://user@localhost/{unsafe_database}")
        restore_res = mgr.restore_pg_dump_backup(
            archive_path, target_database_url="postgresql://user:pass@localhost:5432/k2_restore"
        )
        assert restore_res["status"] == "POSTGRES_RESTORED"
        assert restore_res["integrity_verified"] is True


def test_live_postgresql_pg_dump_and_restore_drill(tmp_path: Path):
    """
    Executes a real pg_dump -> AES-256-GCM encrypt -> decrypt -> pg_restore into a separate
    disposable PostgreSQL database when TEST_POSTGRES_URL and pg_dump/pg_restore are available (NEW-59).
    """
    import os
    import shutil
    from urllib.parse import urlparse
    import psycopg2
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from uuid import uuid4
    from app.domain.models.academic import Department

    pg_url = os.getenv("TEST_POSTGRES_URL")
    if not pg_url:
        pytest.skip("TEST_POSTGRES_URL not set; skipping live PostgreSQL backup/restore drill")
    if not all(shutil.which(cmd) for cmd in ("pg_dump", "pg_restore", "psql")):
        pytest.skip("PostgreSQL client tools unavailable on host PATH")

    clean_url = pg_url.replace("postgresql+psycopg2://", "postgresql://")
    sa_url = clean_url.replace("postgresql://", "postgresql+psycopg2://", 1)
    parsed = urlparse(clean_url)
    restore_db_name = f"k2_restore_drill_{uuid4().hex}"
    admin_url = parsed._replace(path="/postgres").geturl()
    target_url = parsed._replace(path=f"/{restore_db_name}").geturl()
    department_id = str(uuid4())
    source = create_engine(sa_url)

    # Ensure disposable target database exists cleanly
    conn_admin = psycopg2.connect(admin_url)
    conn_admin.autocommit = True
    try:
        with conn_admin.cursor() as cur:
            cur.execute(f'CREATE DATABASE "{restore_db_name}"')
    finally:
        conn_admin.close()

    try:
        with Session(source) as session, session.begin():
            session.add(Department(id=department_id, code=department_id[:8], name="Backup drill fixture"))
        mgr = DatabaseBackupManager(encryption_key="ci-live-postgres-backup-aes256gcm-key")
        archive_path = tmp_path / "live_pg_backup.k2bak"

        pkg = mgr.create_pg_dump_backup(clean_url, archive_path)
        assert pkg["format"] == "K2_PG_DUMP_AES256GCM_V2"
        assert archive_path.stat().st_size > 0

        with pytest.raises(ValueError, match="empty application database"):
            mgr.restore_pg_dump_backup(archive_path, target_database_url=clean_url)

        restore_res = mgr.restore_pg_dump_backup(
            archive_path,
            target_database_url=target_url,
            restore_privileges=True,
        )
        assert restore_res["status"] == "POSTGRES_RESTORED"
        assert restore_res["integrity_verified"] is True
        assert restore_res["privileges_requested"] is True

        # Verify restored database actually contains Alembic revision & core institutional tables
        conn_restored = psycopg2.connect(target_url)
        try:
            with conn_restored.cursor() as cur:
                cur.execute("SELECT version_num FROM alembic_version")
                versions = [r[0] for r in cur.fetchall()]
                assert len(versions) >= 1
                cur.execute(
                    "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'"
                )
                table_count = cur.fetchone()[0]
                assert table_count >= 15
                cur.execute("SELECT name FROM departments WHERE id = %s", (department_id,))
                assert cur.fetchone() == ("Backup drill fixture",)
                cur.execute("SET LOCAL ROLE k2_app")
                cur.execute("SELECT set_config('app.current_role', 'DEVELOPER', true)")
                cur.execute("SELECT count(*) FROM departments WHERE id = %s", (department_id,))
                assert cur.fetchone() == (0,)
        finally:
            conn_restored.close()
    finally:
        with Session(source) as session, session.begin():
            row = session.get(Department, department_id)
            if row is not None:
                session.delete(row)
        source.dispose()
        conn_cleanup = psycopg2.connect(admin_url)
        conn_cleanup.autocommit = True
        try:
            with conn_cleanup.cursor() as cur:
                cur.execute(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
                    (restore_db_name,),
                )
                cur.execute(f'DROP DATABASE IF EXISTS "{restore_db_name}"')
        finally:
            conn_cleanup.close()
