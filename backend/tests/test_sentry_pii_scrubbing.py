"""Unit tests for Sentry PII/biometric scrubbing and fail-safe disabled default."""

from app.core.sentry_setup import init_sentry, scrub_sentry_event


def test_init_sentry_disabled_without_dsn(monkeypatch):
    monkeypatch.delenv("SENTRY_DSN", raising=False)
    assert init_sentry() is False


def test_scrub_sentry_event_removes_biometrics_pii_and_tokens():
    raw_event = {
        "user": {"email": "student@kucet.ac.in", "id": "stu-1"},
        "request": {
            "headers": {"Authorization": "Bearer secret-jwt", "X-Request-Id": "req-1"},
            "data": {"password": "pw", "roll_number": "26CS001", "safe_field": "ok"},
        },
        "extra": {
            "embedding": [0.1] * 128,
            "face_crop_base64": "data:image/jpeg;base64,AAAA",
            "frame_count": 3,
        },
    }
    cleaned = scrub_sentry_event(raw_event, None)
    assert cleaned is not None
    assert "user" not in cleaned
    assert cleaned["request"]["headers"]["Authorization"] == "[REDACTED]"
    assert cleaned["request"]["headers"]["X-Request-Id"] == "req-1"
    assert cleaned["request"]["data"]["password"] == "[REDACTED]"
    assert cleaned["request"]["data"]["roll_number"] == "[REDACTED]"
    assert cleaned["request"]["data"]["safe_field"] == "ok"
    assert cleaned["extra"]["embedding"] == "[REDACTED]"
    assert cleaned["extra"]["face_crop_base64"] == "[REDACTED]"
    assert cleaned["extra"]["frame_count"] == 3


def test_scrub_sentry_event_protects_authenticator_material():
    cleaned = scrub_sentry_event({
        "request": {"data": {"one_time_code": "098765", "code": "012345"}},
        "extra": {
            "setup_key": "test-only-material",
            "recovery_codes": ["a1" * 16],
            "error": {"code": "AUTHENTICATION_FAILED", "reason_code": "MFA_CODE_INVALID"},
        },
    })
    assert cleaned["request"]["data"] == {"one_time_code": "[REDACTED]", "code": "[REDACTED]"}
    assert cleaned["extra"]["setup_key"] == "[REDACTED]"
    assert cleaned["extra"]["recovery_codes"] == "[REDACTED]"
    assert cleaned["extra"]["error"]["code"] == "AUTHENTICATION_FAILED"


def test_scrub_sentry_event_scrubs_exceptions_breadcrumbs_and_stack_frames():
    raw_event = {
        "exception": {
            "values": [
                {
                    "type": "ValueError",
                    "value": "Failed processing student 2612345678 with email john.doe@kucet.ac.in and token=sk-live-12345",
                    "stacktrace": {
                        "frames": [
                            {
                                "filename": "auth_service.py",
                                "vars": {
                                    "password": "super-secret-pw",
                                    "user_email": "john.doe@kucet.ac.in",
                                    "safe_var": 42,
                                },
                            }
                        ]
                    },
                }
            ]
        },
        "breadcrumbs": {
            "values": [
                {
                    "message": "User login attempted with email alice@kucet.ac.in and Bearer eyJhbGciOi...",
                    "data": {"roll_number": "2600000001", "action": "login"},
                }
            ]
        },
        "logentry": {
            "message": "Encountered error for student 2699999999",
            "formatted": "Error trace with email support@kucet.ac.in",
        },
    }

    cleaned = scrub_sentry_event(raw_event, None)
    assert cleaned is not None

    # Verify exception message was sanitized
    exc_val = cleaned["exception"]["values"][0]["value"]
    assert "john.doe@kucet.ac.in" not in exc_val
    assert "[REDACTED_EMAIL]" in exc_val
    assert "2612345678" not in exc_val
    assert "[REDACTED_ROLL]" in exc_val
    assert "sk-live-12345" not in exc_val
    assert "[REDACTED_TOKEN]" in exc_val

    frame = cleaned["exception"]["values"][0]["stacktrace"]["frames"][0]
    assert frame["filename"] == "auth_service.py"
    assert "vars" not in frame

    # Verify breadcrumbs
    bc = cleaned["breadcrumbs"]["values"][0]
    assert "alice@kucet.ac.in" not in bc["message"]
    assert "[REDACTED_EMAIL]" in bc["message"]
    assert "[REDACTED_TOKEN]" in bc["message"]
    assert bc["data"]["roll_number"] == "[REDACTED]"
    assert bc["data"]["action"] == "login"

    # Verify logentry
    assert "2699999999" not in cleaned["logentry"]["message"]
    assert "[REDACTED_ROLL]" in cleaned["logentry"]["message"]
    assert "support@kucet.ac.in" not in cleaned["logentry"]["formatted"]
    assert "[REDACTED_EMAIL]" in cleaned["logentry"]["formatted"]
