"""
K² FRS — SLO Registry & Dead-Letter Queue Management Tests.
Verifies error budget burn tracking, SLO breach detection, poison-pill job quarantine,
and dead-letter queue triage and retry operations.
"""

import pytest
from unittest.mock import MagicMock
from app.core.slo import SLORegistry, ServiceLevelObjective, slo_registry
from app.domain.enums import JobState
from app.domain.models.job import VisionJob
from app.services.queue_service import QueueService


def test_slo_no_data_by_default():
    registry = SLORegistry()
    all_slos = registry.get_all_slos()
    assert all_slos["overall_health"] == "NO_DATA"
    assert all_slos["measured_slos"] == 0
    slo = registry.get_slo("api_availability")
    assert slo["status"] == "NO_DATA"
    assert slo["current_performance"] is None
    assert slo["remaining_budget_percentage"] is None


def test_slo_budget_calculation_and_breach():
    registry = SLORegistry()

    # Record 1000 events with 1 bad event for API availability (budget = 0.1%, allowed bad = 1)
    for _ in range(999):
        registry.record_event("api_availability", is_bad=False)
    registry.record_event("api_availability", is_bad=True)

    slo = registry.get_slo("api_availability")
    assert slo is not None
    assert slo["total_events"] == 1000
    assert slo["bad_events"] == 1
    assert slo["current_performance"] == 99.9
    assert slo["is_breached"] is False
    assert slo["remaining_budget_percentage"] == 0.0

    # 1 more bad event breaches budget
    registry.record_event("api_availability", is_bad=True)
    slo = registry.get_slo("api_availability")
    assert slo["bad_events"] == 2
    assert slo["is_breached"] is True
    assert slo["status"] == "BREACHED"


def test_slo_zero_tolerance_invariant():
    registry = SLORegistry()
    # Decision integrity has error_budget_percentage = 0.0
    slo = registry.get_slo("decision_integrity")
    assert slo["target_percentage"] == 100.0

    # Good event keeps 100%
    registry.record_event("decision_integrity", is_bad=False)
    slo = registry.get_slo("decision_integrity")
    assert slo["is_breached"] is False
    assert slo["remaining_budget_percentage"] == 100.0

    # Single violation immediately breaches zero-tolerance budget
    registry.record_event("decision_integrity", is_bad=True)
    slo = registry.get_slo("decision_integrity")
    assert slo["is_breached"] is True
    assert slo["remaining_budget_percentage"] == 0.0


def test_dead_letter_queue_transition_after_max_attempts():
    db = MagicMock()
    mock_job = VisionJob(
        id="job-dlq-001",
        session_id="session-001",
        frame_id="frame-001",
        status=JobState.RUNNING,
        attempt_count=3,
        max_attempts=3,
    )
    db.execute.return_value.scalar_one_or_none.return_value = mock_job

    # Record failure when attempt_count >= max_attempts
    updated_job = QueueService.record_job_failure(
        db,
        "job-dlq-001",
        worker_id="worker-1",
        lease_token="test-lease",
        error_message="Repeated ONNX engine crash",
        retryable=True,
    )

    assert updated_job.status == JobState.TERMINAL_FAILURE
    assert updated_job.lease_expires_at is None
    assert updated_job.error_message == "Repeated ONNX engine crash"


def test_dead_letter_queue_retry_re_enqueues():
    db = MagicMock()
    mock_job = VisionJob(
        id="job-dlq-002",
        session_id="session-001",
        frame_id="frame-002",
        status=JobState.TERMINAL_FAILURE,
        attempt_count=3,
        max_attempts=3,
        error_message="Corrupted image buffer",
    )
    db.execute.return_value.scalar_one_or_none.return_value = mock_job

    requeued = QueueService.retry_dead_letter_job(db, "job-dlq-002")
    assert requeued.status == JobState.PENDING
    assert requeued.attempt_count == 0
    assert requeued.error_message is None
    assert requeued.worker_id is None


def test_dead_letter_endpoint_requires_admin_and_sanitizes_errors(db_session, seed_data):
    from fastapi.testclient import TestClient
    from unittest.mock import patch
    from app.main import create_application
    from app.core.database import get_db
    from app.core.security import create_access_token

    app = create_application()
    app.dependency_overrides[get_db] = lambda: db_session
    client = TestClient(app)

    # Unauthenticated access must fail (401/403)
    unauth = client.get("/api/v1/health/queue/dead-letter")
    assert unauth.status_code in (401, 403)

    # Faculty access must be denied (403)
    fac_user = seed_data["faculty_user"]
    fac_token = create_access_token(subject=str(fac_user.id), role="FACULTY")
    fac_resp = client.get(
        "/api/v1/health/queue/dead-letter",
        headers={"Authorization": f"Bearer {fac_token}"},
    )
    assert fac_resp.status_code == 403

    # Authenticated admin gets sanitized errors
    admin_user = seed_data["admin_user"]
    admin_token = create_access_token(subject=str(admin_user.id), role="ADMIN")
    mock_job = VisionJob(
        id="j1",
        session_id="s1",
        frame_id="f1",
        status=JobState.TERMINAL_FAILURE,
        attempt_count=3,
        max_attempts=3,
        error_message="OSError: cannot open /var/secret/private/key.pem\nTraceback...",
    )
    with patch.object(QueueService, "get_dead_letter_jobs", return_value=[mock_job]):
        resp = client.get(
            "/api/v1/health/queue/dead-letter",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert resp.status_code == 200
        err_msg = resp.json()["data"][0]["error_message"]
        assert "/var/secret" not in err_msg
        assert "[REDACTED_PATH]" in err_msg
        assert "Traceback" not in err_msg


def test_worker_fencing_and_dead_letter_retry_endpoint(db_session, seed_data):
    from datetime import datetime, timedelta, timezone
    from fastapi.testclient import TestClient
    from app.main import create_application
    from app.core.database import get_db
    from app.core.security import create_access_token
    from app.domain.enums import JobType

    # 1. Worker fencing: stale/wrong worker OR wrong lease_token OR expired lease cannot complete/fail an active job
    leased_job = VisionJob(
        id="job-fence-001",
        session_id="sess-fence",
        frame_id="frame-fence",
        job_type=JobType.FACE_EMBEDDING,
        idempotency_key="idemp-fence-001",
        correlation_id="corr-fence-001",
        status=JobState.RUNNING,
        worker_id="worker-active",
        lease_token="token-generation-2",
        attempt_count=1,
        max_attempts=3,
        lease_expires_at=datetime.now(timezone.utc) + timedelta(seconds=60),
    )
    db_session.add(leased_job)
    db_session.commit()

    with pytest.raises(ValueError, match="stale or fenced"):
        QueueService.complete_job(db_session, "job-fence-001", worker_id="worker-stale", success=True, lease_token="token-generation-2")

    # Even same worker_id with stale lease_token from prior attempt is rejected (NEW-57)
    with pytest.raises(ValueError, match="stale or fenced"):
        QueueService.complete_job(
            db_session,
            "job-fence-001",
            worker_id="worker-active",
            success=True,
            lease_token="token-generation-1-stale",
        )
    assert QueueService.heartbeat(
        db_session,
        "job-fence-001",
        worker_id="worker-active",
        lease_token="token-generation-1-stale",
    ) is False
    with pytest.raises(ValueError, match="not actively leased"):
        QueueService.record_job_failure(
            db_session,
            "job-fence-001",
            error_message="stale worker error",
            worker_id="worker-active",
            lease_token="token-generation-1-stale",
        )

    for missing_token in (None, ""):
        assert not QueueService.heartbeat(db_session, leased_job.id, "worker-active", missing_token)
        with pytest.raises(ValueError, match="stale or fenced"):
            QueueService.record_job_failure(
                db_session, leased_job.id, "err", worker_id="worker-active", lease_token=missing_token,
            )
        with pytest.raises(ValueError, match="stale or fenced"):
            QueueService.complete_job(
                db_session, leased_job.id, "worker-active", success=True, lease_token=missing_token,
            )
    assert leased_job.status == JobState.RUNNING

    # Expired lease on same worker is also rejected on heartbeat & complete_job
    leased_job.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
    db_session.commit()
    assert QueueService.heartbeat(
        db_session,
        "job-fence-001",
        worker_id="worker-active",
        lease_token="token-generation-2",
    ) is False
    with pytest.raises(ValueError, match="stale or fenced"):
        QueueService.complete_job(
            db_session,
            "job-fence-001",
            worker_id="worker-active",
            success=True,
            lease_token="token-generation-2",
        )

    # 2. Reap expired exhausted leases to dead-letter queue
    exhausted_job = VisionJob(
        id="job-exhausted-001",
        session_id="sess-fence",
        frame_id="frame-exhausted",
        job_type=JobType.FACE_EMBEDDING,
        idempotency_key="idemp-exhausted-001",
        correlation_id="corr-exhausted-001",
        status=JobState.LEASED,
        worker_id="worker-crashed",
        attempt_count=3,
        max_attempts=3,
        lease_expires_at=datetime.now(timezone.utc) - timedelta(seconds=10),
    )
    db_session.add(exhausted_job)
    db_session.commit()

    reaped_count = QueueService.reap_expired_exhausted_jobs(db_session)
    db_session.commit()
    assert reaped_count >= 1
    db_session.refresh(exhausted_job)
    assert exhausted_job.status == JobState.TERMINAL_FAILURE

    # 3. Admin retries dead-letter job via authenticated endpoint
    app = create_application()
    app.dependency_overrides[get_db] = lambda: db_session
    client = TestClient(app)
    admin_token = create_access_token(subject=str(seed_data["admin_user"].id), role="ADMIN")
    resp = client.post(
        "/api/v1/health/queue/dead-letter/job-exhausted-001/retry",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["status"] == "PENDING"
    assert resp.json()["data"]["attempt_count"] == 0
