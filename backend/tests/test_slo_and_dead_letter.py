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
