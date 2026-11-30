"""
K² FRS — Queue Service Retryable Failure Reclamation & Backoff Tests.
Verifies WRK-01 (reclaiming RETRYABLE_FAILURE jobs) and WRK-02 (bounded retry counting and terminal failure).
"""

from datetime import datetime, timedelta, timezone
import pytest
from sqlalchemy.orm import Session
from app.domain.enums import JobState, JobType, SessionState
from app.domain.models.job import VisionJob
from app.domain.models.session import AttendanceSession
from app.domain.models.capture import Frame, CaptureBatch
from app.services.queue_service import QueueService, utc_now


def test_retryable_failure_reclaimed_after_backoff(db_session: Session, seed_data):
    """WRK-01: Jobs in RETRYABLE_FAILURE status must be reclaimed by available workers."""
    faculty = seed_data["faculty"]
    offering = seed_data["offering"]

    session = AttendanceSession(
        offering_id=offering.id,
        faculty_id=faculty.id,
        state=SessionState.ROSTER_FROZEN,
        planned_units=1,
    )
    db_session.add(session)
    db_session.flush()

    batch = CaptureBatch(session_id=session.id)
    db_session.add(batch)
    db_session.flush()

    frame = Frame(
        batch_id=batch.id,
        frame_index=0,
        content_sha256="a" * 64,
        width=1920,
        height=1080,
        storage_path="local/test.jpg",
    )
    db_session.add(frame)
    db_session.flush()

    job = VisionJob(
        frame_id=frame.id,
        session_id=session.id,
        job_type=JobType.FRAME_DETECTION,
        status=JobState.PENDING,
        idempotency_key="idemp_retry_01",
        correlation_id="corr_retry_01",
        max_attempts=3,
    )
    db_session.add(job)
    db_session.commit()

    # 1. Initial claim
    claimed = QueueService.claim_jobs(db_session, worker_id="worker-1", limit=1)
    assert len(claimed) == 1
    assert claimed[0].id == job.id
    assert claimed[0].status == JobState.LEASED
    assert claimed[0].attempt_count == 1

    # 2. Worker fails with retryable error
    failed_job = QueueService.complete_job(
        db_session,
        job_id=job.id,
        worker_id="worker-1",
        success=False,
        lease_token=claimed[0].lease_token,
        error_message="Transient GPU memory spike",
    )
    assert failed_job.status == JobState.RETRYABLE_FAILURE
    assert failed_job.lease_expires_at is not None

    # Immediate claim should respect backoff (lease_expires_at > now)
    claimed_too_early = QueueService.claim_jobs(db_session, worker_id="worker-2", limit=1)
    assert len(claimed_too_early) == 0

    # Fast forward past backoff window
    failed_job.lease_expires_at = utc_now() - timedelta(seconds=1)
    db_session.commit()

    # 3. Second claim: must successfully reclaim RETRYABLE_FAILURE job
    reclaimed = QueueService.claim_jobs(db_session, worker_id="worker-2", limit=1)
    assert len(reclaimed) == 1
    assert reclaimed[0].id == job.id
    assert reclaimed[0].status == JobState.LEASED
    assert reclaimed[0].worker_id == "worker-2"
    assert reclaimed[0].attempt_count == 2

    # 4. Fail again to max attempts
    QueueService.complete_job(
        db_session,
        job_id=job.id,
        worker_id="worker-2",
        success=False,
        lease_token=reclaimed[0].lease_token,
        error_message="Second transient error",
    )
    reclaimed[0].lease_expires_at = utc_now() - timedelta(seconds=1)
    db_session.commit()

    reclaimed_3 = QueueService.claim_jobs(db_session, worker_id="worker-3", limit=1)
    assert len(reclaimed_3) == 1
    assert reclaimed_3[0].attempt_count == 3

    terminal_job = QueueService.complete_job(
        db_session,
        job_id=job.id,
        worker_id="worker-3",
        success=False,
        lease_token=reclaimed_3[0].lease_token,
        error_message="Permanent third failure",
    )
    assert terminal_job.status == JobState.TERMINAL_FAILURE

    # 5. Must never be reclaimed again
    never_claimed = QueueService.claim_jobs(db_session, worker_id="worker-4", limit=1)
    assert len(never_claimed) == 0
