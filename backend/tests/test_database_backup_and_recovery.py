"""
K² FRS — Database Backup, Encryption & Disaster Recovery Restoration Drill Tests.
Verifies AES-256 encryption, tamper detection, SHA-256 checksum validation,
automated restoration verification, and Point-In-Time Recovery (PITR) filtering.
"""

import copy
import time
import pytest
from app.core.database_backup import DatabaseBackupManager


def test_backup_creation_and_successful_restoration_drill():
    mgr = DatabaseBackupManager(encryption_key="secret-key-12345")

    tables = {
        "students": [
            {"id": "1", "name": "Student A", "roll_number": "25567T0001", "created_at_ts": 1000.0},
            {"id": "2", "name": "Student B", "roll_number": "25567T0002", "created_at_ts": 2000.0},
        ],
        "attendance_records": [
            {"id": "att1", "session_id": "sess1", "status": "PRESENT_CONFIRMED", "created_at_ts": 1500.0},
        ],
        "biometric_deletion_records": [],
    }

    pkg = mgr.create_encrypted_backup(tables, metadata={"cluster": "kucet-prod"})
    assert pkg["format"] == "K2_ENCRYPTED_BACKUP_V1"
    assert pkg["record_counts"]["students"] == 2
    assert pkg["record_counts"]["attendance_records"] == 1
    assert "ciphertext_base64" in pkg
    assert "signature" in pkg

    # Run restoration drill
    drill = mgr.run_restoration_drill(pkg)
    assert drill["status"] == "DRILL_PASSED"
    assert drill["integrity_verified"] is True
    assert drill["total_tables_verified"] == 3
    assert drill["restored_record_counts"]["students"] == 2
    assert drill["duration_ms"] >= 0


def test_backup_tampering_fails_closed():
    mgr = DatabaseBackupManager(encryption_key="secret-key-12345")
    tables = {"students": [{"id": "1", "name": "Student A"}]}
    pkg = mgr.create_encrypted_backup(tables)

    # 1. Tamper with signature
    tampered_sig = copy.deepcopy(pkg)
    tampered_sig["signature"] = "deadbeef" * 8
    with pytest.raises(PermissionError, match="Backup signature verification failed"):
        mgr.verify_and_decrypt_backup(tampered_sig)

    # 2. Tamper with ciphertext
    tampered_cipher = copy.deepcopy(pkg)
    raw_b64 = list(tampered_cipher["ciphertext_base64"])
    raw_b64[10] = 'A' if raw_b64[10] != 'A' else 'B'
    tampered_cipher["ciphertext_base64"] = "".join(raw_b64)
    with pytest.raises(ValueError, match="checksum mismatch"):
        mgr.verify_and_decrypt_backup(tampered_cipher)


def test_backup_point_in_time_recovery_simulation():
    mgr = DatabaseBackupManager(encryption_key="pitr-key")
    tables = {
        "attendance_records": [
            {"id": "a1", "created_at_ts": 100.0, "status": "PRESENT"},
            {"id": "a2", "created_at_ts": 200.0, "status": "PRESENT"},
            {"id": "a3", "created_at_ts": 300.0, "status": "PRESENT"},  # After incident
        ]
    }
    pkg = mgr.create_encrypted_backup(tables)

    # Restore up to timestamp 250.0 (simulating roll-back before accidental corruption at 300.0)
    drill = mgr.run_restoration_drill(pkg, target_timestamp=250.0)
    assert drill["status"] == "DRILL_PASSED"
    assert drill["restored_record_counts"]["attendance_records"] == 3
    assert drill["pitr_effective_counts"]["attendance_records"] == 2
