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
