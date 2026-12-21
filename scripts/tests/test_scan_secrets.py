"""Unit tests for scripts/scan_secrets.py using synthetic non-secret markers."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import scan_secrets


def test_detects_synthetic_cloud_and_api_tokens_without_leaking_values():
    aws_marker = "AKIA" + "1234567890ABCDEF"
    clerk_marker = "sk_test_" + "a" * 24
    hf_marker = "hf_" + "B" * 24
    gh_marker = "ghp_" + "C" * 36
    pem_marker = "BEGIN " + "RSA PRIVATE KEY"
    content = "\n".join([aws_marker, clerk_marker, hf_marker, gh_marker, pem_marker])

    findings = scan_secrets.scan_text("backend/app/sample.py", content)
    rules = {rule for _, _, rule in findings}
    assert rules == {
        "AWS_ACCESS_KEY",
        "STRIPE_OR_CLERK_TEST_KEY",
        "HUGGINGFACE_TOKEN",
        "GITHUB_TOKEN",
        "PRIVATE_KEY_HEADER",
    }


def test_skips_placeholder_database_uris_and_flags_real_looking_uri():
    placeholder = "DATABASE_URL=postgresql://user:password@pg-primary:5432/frs_k2"
    real_like = "DATABASE_URL=postgresql://prodsvc:S9xK3mP8qR2v@prod.db.example.net:5432/frs"

    assert scan_secrets.scan_text("backend/app/cfg.py", placeholder) == []
    real_like_clean = (
        "DATABASE_URL="
        + "postgre"
        + "sql://prodsvc:"
        + "S9xK3mP8qR2v@aws-0-ap.pooler.supabase.com:5432/postgres"
    )
    findings = scan_secrets.scan_text("backend/app/cfg.py", real_like_clean)
    assert findings == [("backend/app/cfg.py", 1, "POSTGRES_CREDENTIAL_URI")]
    assert scan_secrets.scan_text("backend/.env.example", real_like) == []


def test_forbidden_tracked_paths():
    assert scan_secrets.is_forbidden_tracked_path("backend/.env") is True
    assert scan_secrets.is_forbidden_tracked_path("backend/.env.example") is False
    assert scan_secrets.is_forbidden_tracked_path("apps/teacher_mobile/android/app/google-services.json") is True
    assert scan_secrets.is_forbidden_tracked_path("apps/teacher_mobile/android/app/google-services.example.json") is False
    assert scan_secrets.is_forbidden_tracked_path("KUCET_ID_CARDS.xlsx") is True
    assert scan_secrets.is_forbidden_tracked_path("upload-keystore.jks") is True
    assert scan_secrets.is_forbidden_tracked_path("backend/app/main.py") is False
