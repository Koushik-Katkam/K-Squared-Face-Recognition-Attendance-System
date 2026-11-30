"""
K² FRS — PostgreSQL Bounded Queue Service.
Implements atomic lease claiming, heartbeat renewal, and safe recovery from worker crashes.
"""

from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional
import uuid
from sqlalchemy import select, and_, or_
from sqlalchemy.orm import Session
from app.core.config import settings
from app.domain.enums import JobState
from app.domain.models.job import VisionJob


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class QueueService:

    @staticmethod
    def claim_jobs(
        db: Session,
        worker_id: str,
        limit: int = 5,
    ) -> List[VisionJob]:
        """
        Atomically leases available or expired-lease jobs to a worker.
        """
        now = utc_now()
        lease_window = now + timedelta(seconds=settings.JOB_LEASE_TIMEOUT_SECONDS)

        stmt = (
            select(VisionJob)
            .where(
                and_(
                    VisionJob.attempt_count < VisionJob.max_attempts,
                    or_(
                        VisionJob.status == JobState.PENDING,
                        and_(
                            VisionJob.status == JobState.RETRYABLE_FAILURE,
                            or_(
                                VisionJob.lease_expires_at.is_(None),
                                VisionJob.lease_expires_at <= now,
                            ),
                        ),
                        and_(
                            VisionJob.status.in_([JobState.LEASED, JobState.RUNNING]),
                            VisionJob.lease_expires_at < now,
                        ),
                    ),
                )
            )
            .order_by(VisionJob.created_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        jobs = list(db.execute(stmt).scalars().all())

        claimed_jobs: List[VisionJob] = []
        for job in jobs:
            job.status = JobState.LEASED
            job.worker_id = worker_id
            job.lease_token = str(uuid.uuid4())
            job.lease_expires_at = lease_window
            job.attempt_count += 1
            claimed_jobs.append(job)

        if claimed_jobs:
            db.flush()

        return claimed_jobs

    @staticmethod
    def assert_active_lease(
        db: Session,
        job_id: str,
        worker_id: str,
        lease_token: Optional[str] = None,
    ) -> VisionJob:
        """
        Verifies that the caller holds a currently active, non-expired lease for the job.
        Rejects stale or preempted workers before persisting inference evidence (NEW-57).
        """
        now = utc_now()
        conditions = [
            VisionJob.id == job_id,
            VisionJob.worker_id == worker_id,
            VisionJob.status.in_([JobState.LEASED, JobState.RUNNING]),
            or_(
                VisionJob.lease_expires_at.is_(None),
                VisionJob.lease_expires_at >= now,
            ),
        ]
        if lease_token is not None:
            conditions.append(VisionJob.lease_token == lease_token)

        job = db.execute(select(VisionJob).where(and_(*conditions))).scalar_one_or_none()
        if not job:
            raise ValueError(
                f"Job {job_id} is not actively leased by worker {worker_id} (stale or fenced result rejected)"
            )
        return job

    @staticmethod
    def heartbeat(
        db: Session,
        job_id: str,
        worker_id: str,
        lease_token: Optional[str] = None,
    ) -> bool:
        """Renews active, non-expired lease on long-running vision inference."""
        now = utc_now()
        conditions = [
            VisionJob.id == job_id,
            VisionJob.worker_id == worker_id,
            VisionJob.status.in_([JobState.LEASED, JobState.RUNNING]),
            or_(
                VisionJob.lease_expires_at.is_(None),
                VisionJob.lease_expires_at >= now,
            ),
        ]
        if lease_token is not None:
            conditions.append(VisionJob.lease_token == lease_token)

        stmt = select(VisionJob).where(and_(*conditions))
        job = db.execute(stmt).scalar_one_or_none()
        if not job:
            return False

        job.status = JobState.RUNNING
        job.lease_expires_at = now + timedelta(seconds=settings.JOB_LEASE_TIMEOUT_SECONDS)
        db.flush()
        return True

    @staticmethod
    def reap_expired_exhausted_jobs(db: Session) -> int:
        """Moves LEASED/RUNNING jobs whose lease expired at max_attempts into TERMINAL_FAILURE (DLQ)."""
        now = utc_now()
        stmt = select(VisionJob).where(
            and_(
                VisionJob.status.in_([JobState.LEASED, JobState.RUNNING]),
                VisionJob.lease_expires_at < now,
                VisionJob.attempt_count >= VisionJob.max_attempts,
            )
        )
        expired = list(db.execute(stmt).scalars().all())
        for job in expired:
            job.status = JobState.TERMINAL_FAILURE
            job.lease_expires_at = None
            job.error_message = job.error_message or "Worker lease expired at maximum retry attempts"
        if expired:
            db.flush()
        return len(expired)

    @staticmethod
    def complete_job(
        db: Session,
        job_id: str,
        worker_id: str,
        success: bool,
        error_message: Optional[str] = None,
        lease_token: Optional[str] = None,
    ) -> VisionJob:
        """Marks a job terminal success or failure with strict worker + lease_token fencing."""
        job = QueueService.assert_active_lease(db, job_id, worker_id, lease_token=lease_token)

        if success:
            job.status = JobState.SUCCEEDED
            job.error_message = None
            job.lease_expires_at = None
        else:
            if job.attempt_count >= job.max_attempts:
                job.status = JobState.TERMINAL_FAILURE
                job.lease_expires_at = None
            else:
                job.status = JobState.RETRYABLE_FAILURE
                # Bounded backoff window: min 2s, max 60s
                backoff_seconds = min(60, 2 ** max(1, job.attempt_count))
                job.lease_expires_at = utc_now() + timedelta(seconds=backoff_seconds)
            job.error_message = error_message

        db.flush()
        return job

    @staticmethod
    def record_job_failure(
        db: Session,
        job_id: str,
        error_message: str,
        retryable: bool = True,
        worker_id: Optional[str] = None,
        lease_token: Optional[str] = None,
    ) -> VisionJob:
        """
        Records a job processing failure with bounded retry counting and optional worker fencing.
        Transitions to TERMINAL_FAILURE if attempt_count >= max_attempts or retryable is False.
        """
        now = utc_now()
        conditions = [
            VisionJob.id == job_id,
            VisionJob.status.in_([JobState.LEASED, JobState.RUNNING]),
        ]
        if worker_id is not None:
            conditions.append(VisionJob.worker_id == worker_id)
            conditions.append(
                or_(
                    VisionJob.lease_expires_at.is_(None),
                    VisionJob.lease_expires_at >= now,
                )
            )
        if lease_token is not None:
            conditions.append(VisionJob.lease_token == lease_token)

        stmt = select(VisionJob).where(and_(*conditions))
        job = db.execute(stmt).scalar_one_or_none()
        if not job:
            raise ValueError(f"Job {job_id} not actively leased or already finalized")

        if not retryable or job.attempt_count >= job.max_attempts:
            job.status = JobState.TERMINAL_FAILURE
            job.lease_expires_at = None
        else:
            job.status = JobState.RETRYABLE_FAILURE
            backoff_seconds = min(60, 2 ** max(1, job.attempt_count))
            job.lease_expires_at = now + timedelta(seconds=backoff_seconds)

        job.error_message = error_message
        db.flush()
        return job

    @staticmethod
    def get_dead_letter_jobs(
        db: Session,
        limit: int = 50,
        offset: int = 0,
    ) -> List[VisionJob]:
        """Retrieves terminal failure jobs from the dead-letter queue for inspection and triage."""
        stmt = (
            select(VisionJob)
            .where(VisionJob.status == JobState.TERMINAL_FAILURE)
            .order_by(VisionJob.updated_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(db.execute(stmt).scalars().all())

    @staticmethod
    def retry_dead_letter_job(db: Session, job_id: str) -> VisionJob:
        """Re-enqueues a dead-lettered job for reprocessing, resetting attempts and clearing errors."""
        stmt = select(VisionJob).where(
            and_(
                VisionJob.id == job_id,
                VisionJob.status == JobState.TERMINAL_FAILURE,
            )
        )
        job = db.execute(stmt).scalar_one_or_none()
        if not job:
            raise ValueError(f"Job {job_id} not found in dead-letter queue")

        job.status = JobState.PENDING
        job.attempt_count = 0
        job.lease_expires_at = None
        job.worker_id = None
        job.error_message = None
        db.flush()
        return job

    @staticmethod
    def get_queue_metrics(db: Session) -> Dict[str, int]:
        """Returns consolidated queue depth metrics across all states including dead-letter counts."""
        from sqlalchemy import func
        stmt = select(VisionJob.status, func.count(VisionJob.id)).group_by(VisionJob.status)
        counts = dict(db.execute(stmt).all())
        return {
            "pending": counts.get(JobState.PENDING, 0),
            "leased": counts.get(JobState.LEASED, 0),
            "running": counts.get(JobState.RUNNING, 0),
            "succeeded": counts.get(JobState.SUCCEEDED, 0),
            "retryable_failure": counts.get(JobState.RETRYABLE_FAILURE, 0),
            "dead_letter": counts.get(JobState.TERMINAL_FAILURE, 0),
        }

