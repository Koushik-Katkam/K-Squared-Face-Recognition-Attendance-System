"""
K² FRS — Production-concerns hardening regressions.

Covers fixes from docs/audit/PRODUCTION_CONCERNS_AUDIT.md:
Google-auth rate limiting, security headers on short-circuited responses
(413/429), staff-gated telemetry endpoints, correlation ID in logs,
jittered queue backoff, bounded SLO window, single-probe circuit breaker,
and the sync cursor contract (max row key, never wall-clock now).
"""

import json
import threading
import time

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.testclient import TestClient

from app.core.circuit_breaker import CircuitBreaker, CircuitBreakerOpenException
from app.core.config import settings
from app.core.logging import CorrelationIdFilter, SafePrivacyFormatter, correlation_id_ctx
from app.core.rate_limiter import AUTHENTICATION_RATE_LIMITED_PATHS, SlidingWindowRateLimiter
from app.core.slo import ServiceLevelObjective
from app.domain.models.student import Student
from app.main import create_application
from app.services.queue_service import retry_backoff_seconds


def test_google_auth_is_ip_rate_limited():
    """POST /auth/google must consume the strict login IP limiter like /auth/login."""
    assert "/auth/google" in AUTHENTICATION_RATE_LIMITED_PATHS


def test_security_headers_and_cache_control_on_429():
    """Rate-limited (429) early returns must still carry security headers."""
    app = create_application()
    app.state.api_rate_limiter = SlidingWindowRateLimiter(requests_per_minute=3, burst_limit=3)
    client = TestClient(app)
    response = None
    for _ in range(4):
        # /metrics is no longer limiter-exempt: it runs DB counts per scrape.
        response = client.get("/api/v1/health/metrics")
    assert response is not None and response.status_code == 429
    assert response.headers.get("Retry-After") is not None
    assert response.headers.get("X-Content-Type-Options") == "nosniff"
    assert response.headers.get("Content-Security-Policy") == "default-src 'none'; frame-ancestors 'none'"
    assert response.headers.get("Cache-Control") == "private, no-store"


def test_security_headers_on_413(monkeypatch):
    """Payload-guardrail (413) early returns must still carry security headers."""
    monkeypatch.setattr(settings, "MAX_UPLOAD_SIZE_MB", 0)
    client = TestClient(create_application())
    response = client.post("/api/v1/auth/login", json={"email": "a@b.c", "password": "x"})
    assert response.status_code == 413
    assert response.headers.get("X-Content-Type-Options") == "nosniff"
    assert response.headers.get("Cache-Control") == "private, no-store"


def test_telemetry_endpoints_require_staff_auth():
    """/slos and /circuit-breakers must not be anonymously enumerable."""
    client = TestClient(create_application())
    for path in ("/api/v1/health/slos", "/api/v1/health/circuit-breakers"):
        response = client.get(path)
        assert response.status_code in (401, 403), path
    # Liveness stays public for container probes.
    assert client.get("/api/v1/health/liveness").status_code == 200


def test_correlation_id_reaches_log_records(monkeypatch):
    """The ContextVar set by middleware must appear in formatted JSON logs."""
    monkeypatch.setattr(settings, "LOG_FORMAT", "json")
    token = correlation_id_ctx.set("corr-test-123")
    try:
        record = logging_record()
        assert CorrelationIdFilter().filter(record) is True
        assert record.correlation_id == "corr-test-123"
        payload = json.loads(SafePrivacyFormatter().format(record))
        assert payload["correlation_id"] == "corr-test-123"
    finally:
        correlation_id_ctx.reset(token)


def logging_record():
    import logging

    return logging.LogRecord(
        name="test", level=logging.INFO, pathname=__file__, lineno=1,
        msg="hello", args=(), exc_info=None,
    )


def test_retry_backoff_is_bounded_and_jittered():
    for _ in range(50):
        first = retry_backoff_seconds(1)
        assert 2.0 <= first <= 2.4  # base 2s + up to 20% jitter
        capped = retry_backoff_seconds(10)
        assert 60.0 <= capped <= 72.0  # capped base 60s + up to 20% jitter


def test_slo_event_window_is_bounded():
    slo = ServiceLevelObjective(
        id="x", name="x", description="x", target_percentage=99.0,
        time_window_days=30, sli_measurement_unit="percentage",
        error_budget_percentage=1.0, alert_burn_rate_1h=1.0,
    )
    assert slo._events.maxlen == 100_000


def test_circuit_breaker_half_open_admits_single_probe():
    breaker = CircuitBreaker(name="probe-test", failure_threshold=1, recovery_timeout=0.05)
    try:
        breaker.call(lambda: (_ for _ in ()).throw(RuntimeError("down")))
    except RuntimeError:
        pass
    assert breaker.state.value == "OPEN"
    time.sleep(0.06)
    assert breaker.state.value == "HALF_OPEN"

    release = threading.Event()
    probe_result = {}

    def slow_probe():
        release.wait(timeout=5)
        return "recovered"

    def run_probe():
        probe_result["value"] = breaker.call(slow_probe)

    thread = threading.Thread(target=run_probe)
    thread.start()
    time.sleep(0.1)
    # Concurrent caller must be rejected while the single probe is in flight.
    with pytest.raises(CircuitBreakerOpenException):
        breaker.call(lambda: "should-not-run")
    release.set()
    thread.join(timeout=5)
    assert probe_result["value"] == "recovered"


def test_sync_status_cursor_is_max_row_key(db_session: Session, seed_data):
    """latest_cursor must equal max(Student.updated_at), never wall-clock now."""
    from app.services.sync_service import SyncService

    admin = seed_data["admin_user"]
    expected = db_session.scalar(select(func.max(Student.updated_at)))
    summary = SyncService.get_sync_status_summary(db_session, user=admin, since_cursor=None)
    assert expected is not None
    assert summary["latest_cursor"] == expected.isoformat()

    # Resuming from that cursor reports zero pending (no skipped/duplicated rows).
    resumed = SyncService.get_sync_status_summary(
        db_session, user=admin, since_cursor=summary["latest_cursor"]
    )
    assert resumed["pending_changes"] == 0
    # Empty delta retains the caller's cursor instead of advancing to `now`.
    assert resumed["latest_cursor"] == summary["latest_cursor"]


def test_sync_push_batch_capped_at_500(monkeypatch, db_session: Session, seed_data):
    """Oversized decrypted push batches are rejected before any DB writes."""
    from app.core import sync_crypto
    from app.core.errors import BusinessRuleViolationError
    from app.services.sync_service import SyncService

    oversized = json.dumps({"operations": [{"op_id": str(i)} for i in range(501)]}).encode()
    monkeypatch.setattr(
        sync_crypto.SyncCryptoAuthority, "decrypt_from_client",
        staticmethod(lambda envelope, expected_aad=None: oversized),
    )
    with pytest.raises(BusinessRuleViolationError) as excinfo:
        SyncService.decrypt_push_operations(seed_data["admin_user"], envelope=None)
    assert excinfo.value.reason_code == "SYNC_BATCH_TOO_LARGE"
