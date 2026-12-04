"""
K² FRS — Worker Queue Lease Fencing, Dead-Letter Exhaustion & Outbox Throughput Stress Suite.
"""

import asyncio
from datetime import timedelta
import hashlib
import pytest

from app.domain.enums import JobState, JobType, SessionState
from app.domain.models.capture import CaptureBatch, Frame
from app.domain.models.job import VisionJob
from app.domain.models.outbox import OutboxEvent
from app.domain.models.session import AttendanceSession
from app.schemas.events import EventMessage, RealtimeEventType
from app.services.event_broadcaster import EventBroadcaster
from app.services.queue_service import QueueService, utc_now


def _create_jobs(db_session, seed_data, count: int, *, max_attempts: int = 3) -> list[VisionJob]:
    session = AttendanceSession(
        offering_id=seed_data["offering"].id,
        faculty_id=seed_data["faculty"].id,
        state=SessionState.CAPTURING,
    )
    db_session.add(session)
    db_session.flush()

    batch = CaptureBatch(session_id=session.id)
    db_session.add(batch)
    db_session.flush()

    jobs: list[VisionJob] = []
    for idx in range(count):
        digest = hashlib.sha256(f"stress_frame_{idx}".encode()).hexdigest()
        frame = Frame(
            batch_id=batch.id,
            storage_path=f"/tmp/stress_frame_{idx}.jpg",
            frame_index=idx,
            content_sha256=digest,
            width=1920,
            height=1080,
        )
        db_session.add(frame)
        db_session.flush()
        job = VisionJob(
            session_id=session.id,
            frame_id=frame.id,
            job_type=JobType.FRAME_DETECTION,
            status=JobState.PENDING,
            max_attempts=max_attempts,
            idempotency_key=f"stress-job-{idx}-{digest[:12]}",
            correlation_id=f"corr-stress-{idx}",
        )
        db_session.add(job)
        jobs.append(job)
    db_session.flush()
    return jobs


def test_queue_batch_claiming_lease_fencing_and_dead_letter_stress(db_session, seed_data):
    """Stress-test 60 queued jobs across claim batches, stale-token fencing, retries, and DLQ reaping."""
    jobs = _create_jobs(db_session, seed_data, count=60, max_attempts=3)
    assert len(jobs) == 60

    # Claim all 60 jobs across 2 competing workers in chunks of 10
    claimed_ids = set()
    leases: list[tuple[str, str, str]] = []
    for round_idx in range(6):
        worker_id = f"worker-{round_idx % 2}"
        batch = QueueService.claim_jobs(db_session, worker_id=worker_id, limit=10)
        assert len(batch) == 10
        for item in batch:
            assert item.id not in claimed_ids
            claimed_ids.add(item.id)
            leases.append((item.id, worker_id, item.lease_token))

    assert QueueService.claim_jobs(db_session, worker_id="worker-extra", limit=10) == []

    # 1. Heartbeat works with valid token and rejects wrong worker or wrong token
    first_id, first_worker, first_token = leases[0]
    assert QueueService.heartbeat(db_session, first_id, first_worker, first_token) is True
    assert QueueService.heartbeat(db_session, first_id, "wrong-worker", first_token) is False
    assert QueueService.heartbeat(db_session, first_id, first_worker, "stale-token") is False

    # 2. First 30 jobs succeed; stale completion rejected after success
    for job_id, worker_id, lease_token in leases[:30]:
        done = QueueService.complete_job(db_session, job_id, worker_id, True, lease_token=lease_token)
        assert done.status == JobState.SUCCEEDED
        with pytest.raises(ValueError, match="stale or fenced"):
            QueueService.complete_job(db_session, job_id, worker_id, False, lease_token=lease_token)

    # 3. Next 20 jobs exhaust retry budget (3 attempts total -> TERMINAL_FAILURE DLQ)
    for job_id, worker_id, lease_token in leases[30:50]:
        # Attempt 1 failure -> RETRYABLE_FAILURE
        failed_1 = QueueService.record_job_failure(
            db_session, job_id, "Transient GPU timeout", retryable=True, worker_id=worker_id, lease_token=lease_token
        )
        assert failed_1.status == JobState.RETRYABLE_FAILURE
        # Simulate backoff elapsed so worker re-claims
        failed_1.lease_expires_at = utc_now() - timedelta(seconds=1)
        db_session.flush()

        reclaimed_2 = QueueService.claim_jobs(db_session, worker_id="worker-retry", limit=1)
        assert len(reclaimed_2) == 1 and reclaimed_2[0].id == job_id
        # Old token must be fenced out
        with pytest.raises(ValueError, match="stale or fenced"):
            QueueService.complete_job(db_session, job_id, worker_id, True, lease_token=lease_token)

        failed_2 = QueueService.record_job_failure(
            db_session, job_id, "Second failure", retryable=True, worker_id="worker-retry", lease_token=reclaimed_2[0].lease_token
        )
        failed_2.lease_expires_at = utc_now() - timedelta(seconds=1)
        db_session.flush()

        reclaimed_3 = QueueService.claim_jobs(db_session, worker_id="worker-final", limit=1)
        assert len(reclaimed_3) == 1 and reclaimed_3[0].id == job_id
        terminal = QueueService.record_job_failure(
            db_session, job_id, "Poison pill", retryable=True, worker_id="worker-final", lease_token=reclaimed_3[0].lease_token
        )
        assert terminal.status == JobState.TERMINAL_FAILURE

    # 4. Remaining 10 jobs expire while at max_attempts and get reaped by reaper
    for job_id, _, _ in leases[50:]:
        job_row = db_session.get(VisionJob, job_id)
        job_row.attempt_count = 3
        job_row.lease_expires_at = utc_now() - timedelta(seconds=5)
    db_session.flush()

    reaped = QueueService.reap_expired_exhausted_jobs(db_session)
    assert reaped == 10

    metrics = QueueService.get_queue_metrics(db_session)
    assert metrics["succeeded"] == 30
    assert metrics["dead_letter"] == 30
    assert metrics["pending"] == 0

    # 5. Re-enqueue a dead-lettered job cleanly
    dlq = QueueService.get_dead_letter_jobs(db_session, limit=50)
    assert len(dlq) == 30
    requeued = QueueService.retry_dead_letter_job(db_session, dlq[0].id)
    assert requeued.status == JobState.PENDING
    assert requeued.attempt_count == 0
    assert requeued.lease_token is None


@pytest.mark.asyncio
async def test_outbox_high_volume_publish_dispatch_and_eviction_replay_stress(db_session):
    """Publish 200 outbox events, dispatch all batches, clear memory, and replay exact suffix."""
    broadcaster = EventBroadcaster(buffer_size=32)
    channel = "session:stress-outbox-200"
    event_ids: list[str] = []

    for idx in range(200):
        ev = EventMessage(
            event_type=RealtimeEventType.SESSION_STATE_CHANGED,
            channel=channel,
            payload={"seq": idx},
        )
        await broadcaster.publish(ev, db=db_session)
        event_ids.append(ev.event_id)
    db_session.commit()

    # Dispatch in loop until all 200 rows are marked published (default batch limit is 100)
    total_dispatched = 0
    while True:
        count = broadcaster.dispatch_pending_outbox_events(db_session)
        db_session.commit()
        total_dispatched += count
        if count == 0:
            break
    assert total_dispatched == 200

    unpublished = db_session.query(OutboxEvent).filter(OutboxEvent.is_published.is_(False)).count()
    assert unpublished == 0

    # Page through all 200 published rows via read_published_page in chunks of 60
    paged_events: list[EventMessage] = []
    cursor = None
    while True:
        page, cursor = broadcaster.read_published_page(db_session, {channel}, cursor, limit=60)
        if not page:
            break
        paged_events.extend(page)
    assert len(paged_events) == 200
    assert sorted(ev.payload["seq"] for ev in paged_events) == list(range(200))

    # Evict memory buffer and replay the exact final 49 events via subscribe()
    broadcaster._history.clear()
    cursor_event_id = paged_events[150].event_id
    expected_tail = [ev.payload["seq"] for ev in paged_events[151:]]

    async def collect_tail() -> list[EventMessage]:
        replayed: list[EventMessage] = []
        async for ev in broadcaster.subscribe(
            allowed_channels={channel},
            last_event_id=cursor_event_id,
            db=db_session,
        ):
            replayed.append(ev)
            if len(replayed) == len(expected_tail):
                break
        return replayed

    replayed_tail = await asyncio.wait_for(collect_tail(), timeout=3.0)
    assert [ev.payload["seq"] for ev in replayed_tail] == expected_tail
