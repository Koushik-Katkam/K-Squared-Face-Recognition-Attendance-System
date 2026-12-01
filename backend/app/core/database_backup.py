"""
K² FRS — Database Backup, AES-256-GCM Encryption, and PostgreSQL Restoration Engine.
Uses authenticated AES-256-GCM encryption (cryptography.hazmat.AESGCM), mandatory secret key
provisioning (fail-closed, zero hardcoded keys), and real PostgreSQL pg_dump / pg_restore tooling.
"""

import base64
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

logger = logging.getLogger(__name__)

_AAD_SNAPSHOT = b"K2_AES256GCM_SNAPSHOT_V2"
_AAD_PG_DUMP = b"K2_AES256GCM_PGDUMP_V2"
_MIN_KEY_LEN = 16


class DatabaseBackupManager:
    """
    Manages AES-256-GCM encrypted database backups and PostgreSQL pg_dump/pg_restore execution.
    Fails closed when no backup encryption key is configured.
    """

    def __init__(self, encryption_key: Optional[str] = None):
        raw_key = encryption_key if encryption_key is not None else os.getenv("BACKUP_ENCRYPTION_KEY")
        if not raw_key or not raw_key.strip():
            raise ValueError(
                "BACKUP_ENCRYPTION_KEY is required for backup encryption/decryption; refusing hardcoded fallback key."
            )
        if len(raw_key.strip()) < _MIN_KEY_LEN:
            raise ValueError(
                f"BACKUP_ENCRYPTION_KEY must be at least {_MIN_KEY_LEN} characters long."
            )
        self._master_secret = raw_key.strip().encode("utf-8")

    def _derive_aes256_key(self, salt: bytes) -> bytes:
        """Derives a 256-bit (32-byte) AES-GCM key from the master secret and random salt via HKDF-SHA256."""
        hkdf = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            info=b"k2-frs-database-backup-v2",
        )
        return hkdf.derive(self._master_secret)

    def _encrypt_aes256_gcm(self, plaintext: bytes, aad: bytes) -> Dict[str, str]:
        """Encrypts bytes with AES-256-GCM using a fresh 128-bit HKDF salt and 96-bit nonce."""
        salt = os.urandom(16)
        nonce = os.urandom(12)
        aes_key = self._derive_aes256_key(salt)
        ciphertext = AESGCM(aes_key).encrypt(nonce, plaintext, aad)
        return {
            "cipher": "AES-256-GCM",
            "kdf": "HKDF-SHA256",
            "salt_b64": base64.b64encode(salt).decode("ascii"),
            "nonce_b64": base64.b64encode(nonce).decode("ascii"),
            "ciphertext_b64": base64.b64encode(ciphertext).decode("ascii"),
            "ciphertext_sha256": hashlib.sha256(ciphertext).hexdigest(),
        }

    def _decrypt_aes256_gcm(self, envelope: Dict[str, Any], aad: bytes) -> bytes:
        """Verifies GCM authentication tag and decrypts ciphertext, failing closed on tampering or wrong key."""
        if envelope.get("cipher") != "AES-256-GCM":
            raise ValueError(f"Unsupported cipher algorithm: {envelope.get('cipher')}")

        salt = base64.b64decode(envelope["salt_b64"])
        nonce = base64.b64decode(envelope["nonce_b64"])
        ciphertext = base64.b64decode(envelope["ciphertext_b64"])

        expected_sha = envelope.get("ciphertext_sha256")
        if expected_sha and hashlib.sha256(ciphertext).hexdigest() != expected_sha:
            raise ValueError("Encrypted backup ciphertext SHA-256 checksum mismatch")

        aes_key = self._derive_aes256_key(salt)
        try:
            return AESGCM(aes_key).decrypt(nonce, ciphertext, aad)
        except InvalidTag as exc:
            raise PermissionError(
                "AES-256-GCM authentication tag verification failed (tampered data or wrong encryption key)"
            ) from exc

    # ------------------------------------------------------------------
    # Real PostgreSQL pg_dump / pg_restore Disaster Recovery Methods
    # ------------------------------------------------------------------
    @staticmethod
    def _build_safe_pg_env(database_url: str) -> Dict[str, str]:
        """
        Validates PostgreSQL connection URL components strictly against allowlists and
        populates libpq environment variables so credentials and user inputs never appear
        in subprocess CLI argument vectors (CWE-88 Command Argument Injection prevention).
        """
        import re
        from urllib.parse import unquote

        if any(ch in database_url for ch in ("\0", "\r", "\n")):
            raise ValueError("Control characters are forbidden in database URL.")

        pg_url = database_url
        if pg_url.startswith("postgresql+"):
            pg_url = "postgresql://" + pg_url.split("://", 1)[1]

        parsed = urlparse(pg_url)
        if parsed.scheme not in ("postgresql", "postgres"):
            raise ValueError(f"PostgreSQL URL required, got scheme '{parsed.scheme}'")

        host = (parsed.hostname or "").strip()
        if not host or host.startswith("-") or not re.fullmatch(r"[A-Za-z0-9._:\-]+", host):
            raise ValueError("Invalid or unsafe PostgreSQL hostname.")

        dbname = unquote((parsed.path or "").lstrip("/")).strip()
        if not dbname or dbname.startswith("-") or not re.fullmatch(r"[A-Za-z0-9_.\-]+", dbname):
            raise ValueError("Invalid or unsafe PostgreSQL database name.")

        env = os.environ.copy()
        env["PGHOST"] = host
        env["PGDATABASE"] = dbname
        if parsed.port is not None:
            env["PGPORT"] = str(int(parsed.port))
        if parsed.username:
            user = unquote(parsed.username)
            if not re.fullmatch(r"[A-Za-z0-9_.\-@]+", user):
                raise ValueError("Invalid PostgreSQL username character sequence.")
            env["PGUSER"] = user
        if parsed.password:
            env["PGPASSWORD"] = unquote(parsed.password)
        return env

    def create_pg_dump_backup(
        self,
        database_url: str,
        output_path: Path,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Executes real PostgreSQL `pg_dump --format=custom` against `database_url`,
        encrypts the dump with AES-256-GCM, and writes an authenticated archive package.
        """
        pg_dump_bin = shutil.which("pg_dump")
        if not pg_dump_bin:
            raise RuntimeError("pg_dump binary not found on PATH; PostgreSQL client tools are required.")

        pg_env = self._build_safe_pg_env(database_url)
        start = time.time()
        with tempfile.NamedTemporaryFile(suffix=".dump", delete=False) as tmp:
            tmp_dump_path = Path(tmp.name).resolve()

        try:
            cmd = [
                pg_dump_bin,
                "--format=custom",
                "--no-owner",
                "--file",
                str(tmp_dump_path),
            ]
            proc = subprocess.run(cmd, env=pg_env, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                raise RuntimeError(f"pg_dump failed (exit {proc.returncode}): {proc.stderr.strip()}")

            raw_dump = tmp_dump_path.read_bytes()
        finally:
            if tmp_dump_path.exists():
                tmp_dump_path.unlink()

        enc = self._encrypt_aes256_gcm(raw_dump, _AAD_PG_DUMP)
        pkg = {
            "format": "K2_PG_DUMP_AES256GCM_V2",
            "timestamp": time.time(),
            "dump_duration_ms": round((time.time() - start) * 1000, 2),
            "plaintext_bytes": len(raw_dump),
            "plaintext_sha256": hashlib.sha256(raw_dump).hexdigest(),
            "metadata": metadata or {},
            **enc,
        }
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(pkg, indent=2), encoding="utf-8")
        return pkg

    def restore_pg_dump_backup(
        self,
        backup_path: Path,
        target_database_url: Optional[str] = None,
        verify_only: bool = False,
        *,
        restore_privileges: bool = False,
    ) -> Dict[str, Any]:
        """
        Decrypts an AES-256-GCM pg_dump archive and runs `pg_restore` into `target_database_url`
        (or `pg_restore --list` archive structural verification if `verify_only=True`).
        """
        pg_restore_bin = shutil.which("pg_restore")
        if not pg_restore_bin:
            raise RuntimeError("pg_restore binary not found on PATH; PostgreSQL client tools are required.")

        pkg = json.loads(backup_path.read_text(encoding="utf-8"))
        if pkg.get("format") != "K2_PG_DUMP_AES256GCM_V2":
            raise ValueError(f"Unsupported pg_dump archive format: {pkg.get('format')}")

        start = time.time()
        raw_dump = self._decrypt_aes256_gcm(pkg, _AAD_PG_DUMP)
        if hashlib.sha256(raw_dump).hexdigest() != pkg.get("plaintext_sha256"):
            raise ValueError("Decrypted pg_dump SHA-256 checksum mismatch")

        with tempfile.TemporaryDirectory(prefix="k2-restore-") as scratch:
            tmp_dump_path = Path(scratch) / "archive.dump"
            tmp_dump_path.write_bytes(raw_dump)
            if verify_only:
                cmd = [pg_restore_bin, "--list", "--", str(tmp_dump_path)]
                proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
                if proc.returncode != 0:
                    raise RuntimeError(f"pg_restore --list failed (exit {proc.returncode}).")
                toc_entries = [l for l in proc.stdout.splitlines() if l.strip() and not l.startswith(";")]
                return {
                    "status": "ARCHIVE_VERIFIED",
                    "toc_entry_count": len(toc_entries),
                    "duration_ms": round((time.time() - start) * 1000, 2),
                }

            if not target_database_url:
                raise ValueError("target_database_url is required when executing full pg_restore.")

            pg_env = self._build_safe_pg_env(target_database_url)
            if pg_env["PGDATABASE"] in {"postgres", "template0", "template1"}:
                raise ValueError("Restore requires an empty application database, not a maintenance database.")

            # Require a fresh destination, including for legacy archives without source metadata.
            psql_bin = shutil.which("psql")
            if not psql_bin:
                raise RuntimeError("psql is required to verify the restore target is empty.")
            inspect_target = (
                "SELECT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname <> 'public' "
                "AND nspname <> 'information_schema' AND left(nspname, 3) <> 'pg_') OR "
                "EXISTS (SELECT 1 FROM pg_depend WHERE refclassid = 'pg_namespace'::regclass "
                "AND refobjid = 'public'::regnamespace)"
            )
            preflight = subprocess.run(
                [psql_bin, "-XAtw", "--command", inspect_target],
                env=pg_env, capture_output=True, text=True, check=False,
            )
            if preflight.returncode != 0 or preflight.stdout.strip() != "f":
                raise ValueError("Restore target must be a verified empty application database.")

            cmd = [
                pg_restore_bin,
                "--single-transaction",
                "--exit-on-error",
                "--no-owner",
                *([] if restore_privileges else ["--no-acl"]),
                "--dbname",
                pg_env["PGDATABASE"],
                "--",
                str(tmp_dump_path),
            ]
            proc = subprocess.run(cmd, env=pg_env, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                raise RuntimeError(f"pg_restore failed (exit {proc.returncode}); PostgreSQL aborted the restore transaction.")
            return {
                "status": "POSTGRES_RESTORED",
                "duration_ms": round((time.time() - start) * 1000, 2),
                "integrity_verified": True,
                "privileges_requested": restore_privileges,
            }

    # ------------------------------------------------------------------
    # Structured Snapshot Serialization (AES-256-GCM, Test & Export Helper)
    # ------------------------------------------------------------------
    def create_encrypted_backup(
        self,
        tables_data: Dict[str, List[Dict[str, Any]]],
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Serializes and encrypts structured table dictionaries using AES-256-GCM.
        Note: For full disaster recovery of live PostgreSQL clusters, use create_pg_dump_backup().
        """
        now_ts = time.time()
        raw_payload = {
            "version": "2.0",
            "timestamp": now_ts,
            "metadata": metadata or {},
            "tables": tables_data,
        }
        json_bytes = json.dumps(raw_payload, sort_keys=True, default=str).encode("utf-8")
        unencrypted_sha256 = hashlib.sha256(json_bytes).hexdigest()

        enc = self._encrypt_aes256_gcm(json_bytes, _AAD_SNAPSHOT)
        return {
            "format": "K2_ENCRYPTED_SNAPSHOT_AES256GCM_V2",
            "timestamp": now_ts,
            "record_counts": {table: len(rows) for table, rows in tables_data.items()},
            "unencrypted_sha256": unencrypted_sha256,
            **enc,
        }

    def verify_and_decrypt_backup(self, backup_package: Dict[str, Any]) -> Dict[str, Any]:
        """
        Verifies AES-256-GCM authentication tag and SHA-256 digests, then decrypts snapshot payload.
        """
        if backup_package.get("format") != "K2_ENCRYPTED_SNAPSHOT_AES256GCM_V2":
            raise ValueError(f"Unsupported backup package format: {backup_package.get('format')}")

        decrypted_bytes = self._decrypt_aes256_gcm(backup_package, _AAD_SNAPSHOT)
        actual_unenc_sha256 = hashlib.sha256(decrypted_bytes).hexdigest()
        if actual_unenc_sha256 != backup_package["unencrypted_sha256"]:
            raise ValueError("Decrypted plaintext SHA-256 checksum mismatch")

        return json.loads(decrypted_bytes.decode("utf-8"))

    def run_restoration_drill(
        self,
        backup_package: Dict[str, Any],
        target_timestamp: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Executes a snapshot verification drill validating AES-256-GCM decryption and record integrity.
        """
        start_time = time.time()
        payload = self.verify_and_decrypt_backup(backup_package)

        tables = payload.get("tables", {})
        restored_counts: Dict[str, int] = {}
        pitr_filtered_counts: Dict[str, int] = {}

        for table_name, rows in tables.items():
            restored_counts[table_name] = len(rows)
            if target_timestamp is not None:
                filtered_rows = [
                    r for r in rows
                    if r.get("created_at_ts", r.get("timestamp", 0)) <= target_timestamp
                ]
                pitr_filtered_counts[table_name] = len(filtered_rows)
            else:
                pitr_filtered_counts[table_name] = len(rows)

        duration_ms = round((time.time() - start_time) * 1000, 2)
        return {
            "status": "SNAPSHOT_DRILL_PASSED",
            "backup_timestamp": payload.get("timestamp"),
            "pitr_target_timestamp": target_timestamp,
            "duration_ms": duration_ms,
            "total_tables_verified": len(tables),
            "restored_record_counts": restored_counts,
            "pitr_effective_counts": pitr_filtered_counts,
            "integrity_verified": True,
        }
