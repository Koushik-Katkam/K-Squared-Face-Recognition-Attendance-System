"""
K² FRS — Phase 0 Configuration Boundary & Contract Parity Tests.
"""

import json
import subprocess
import sys
from pathlib import Path
import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.main import create_application


def test_production_and_staging_reject_insecure_secret_key():
    for env in ("production", "staging"):
        with pytest.raises(ValidationError):
            Settings(
                ENVIRONMENT=env,
                DATABASE_URL="postgresql://user:pass@db.example.com:5432/k2",
                SECRET_KEY="dev_insecure_secret_key_change_in_production_min_32_bytes_len",
            )


def test_production_scrubs_dev_hosts_and_origins():
    import base64

    cfg = Settings(
        ENVIRONMENT="production",
        DATABASE_URL="postgresql://user:pass@db.example.com:5432/k2",
        SECRET_KEY="A" * 40,
        AUTH_MFA_ENCRYPTION_KEY=base64.urlsafe_b64encode(b"m" * 32).decode("ascii"),
    )
    assert cfg.DEMO_ENABLED is False
    assert cfg.AUTH_REQUIRE_PRIVILEGED_MFA is True
    assert all("localhost" not in o and "ngrok-free.dev" not in o for o in cfg.ALLOWED_ORIGINS)
    assert all("localhost" not in h and "ngrok-free.dev" not in h for h in cfg.ALLOWED_HOSTS)


def test_contract_parity_checker_passes():
    repo_root = Path(__file__).resolve().parent.parent.parent
    res = subprocess.run(
        [sys.executable, str(repo_root / "scripts" / "sync_contracts.py"), "--check"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"Contract parity check failed:\n{res.stdout}\n{res.stderr}"


def test_canonical_openapi_matches_fastapi_schema():
    repo_root = Path(__file__).resolve().parents[2]
    canonical = json.loads((repo_root / "packages" / "contracts" / "openapi.json").read_text(encoding="utf-8"))
    generated = json.loads(json.dumps(create_application().openapi()))
    assert canonical == generated
