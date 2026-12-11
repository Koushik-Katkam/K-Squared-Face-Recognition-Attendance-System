"""
K² FRS — Bounded Vision Job Queue Model.
Supports atomic leasing, bounded retry backoff, and idempotent job execution.
"""

from datetime import datetime, timezone
import uuid
from typing import Optional
from sqlalchemy import (
    String,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    Index,
)
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base
from app.domain.enums import JobState, JobType


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class VisionJob(Base):
    """
    PostgreSQL-backed bounded queue job.
    Vision worker claims jobs using atomic UPDATE ... WHERE status='PENDING' ... RETURNING.
    """
    __tablename__ = "vision_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    job_type: Mapped[JobType] = mapped_column(String(30), default=JobType.FRAME_DETECTION, nullable=False)
    frame_id: Mapped[str] = mapped_column(String(36), ForeignKey("frames.id"), nullable=False, index=True)
    session_id: Mapped[str] = mapped_column(String(36), ForeignKey("attendance_sessions.id"), nullable=False, index=True)
    status: Mapped[JobState] = mapped_column(String(30), default=JobState.PENDING, nullable=False)

    worker_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    lease_token: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    lease_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, nullable=False)

    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    correlation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    error_message: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    __table_args__ = (
        # Claim query filters status/lease and orders by created_at
        # (queue_service.claim_jobs); the index must lead with those columns.
        Index("idx_job_claim_scan", "status", "lease_expires_at", "created_at"),
    )


class WorkerHeartbeat(Base):
    """
    Persistent heartbeat table updated by VisionWorker loops so API /health/readiness
    and /metrics probes observe real worker liveness and model hash parity across processes.
    """
    __tablename__ = "worker_heartbeats"

    worker_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    status: Mapped[str] = mapped_column(String(30), default="STARTING", nullable=False)
    last_heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True, nullable=False)
    models_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    detector_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    recognizer_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    processed_jobs_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
