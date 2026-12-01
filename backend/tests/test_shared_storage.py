"""
K² FRS -- Shared Storage Architecture & Worker Access Tests.
Verifies that ingress API persists frames to configured STORAGE_DIR and
that vision worker resolves and processes frames from that shared path.
"""

import io
import os
import pytest
from pathlib import Path
from PIL import Image
from sqlalchemy.orm import Session
from app.core.config import settings
from app.domain.enums import SessionState
from app.domain.models.session import AttendanceSession, RosterSnapshot
from app.domain.models.capture import Frame
from app.domain.models.job import VisionJob
from app.services.ingress_service import IngressService
from app.worker.worker import VisionWorker


def test_ingress_saves_frame_to_configured_storage_dir(db_session: Session, seed_data):
    """
    P0.6: Frame ingress must persist bytes into settings.STORAGE_DIR,
    record absolute storage_path, and strip metadata.
    """
    faculty = seed_data["faculty"]
    offering = seed_data["offering"]

    session = AttendanceSession(
        offering_id=offering.id,
        faculty_id=faculty.id,
        state=SessionState.ROSTER_FROZEN,
        planned_units=2,
    )
    db_session.add(session)
    db_session.flush()

    # Generate a valid clean JPEG
    img = Image.new("RGB", (320, 240), color=(73, 109, 137))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    raw_bytes = buf.getvalue()

    frame = IngressService.process_frame_upload(
        db=db_session,
        session_id=session.id,
        batch_id="batch_shared_01",
        frame_index=0,
        raw_bytes=raw_bytes,
        correlation_id="corr_storage_01",
    )

    # A lost upload acknowledgement may be retried after the worker has begun.
    assert IngressService.process_frame_upload(
        db_session, session.id, "batch_shared_01", 0, raw_bytes, "retry"
    ).id == frame.id
    from sqlalchemy import select
    assert len(db_session.scalars(select(VisionJob).where(VisionJob.frame_id == frame.id)).all()) == 1

    from app.core.errors import IdempotencyConflictError
    import pytest
    different = io.BytesIO()
    Image.new("RGB", (320, 240), "white").save(different, format="JPEG")
    with pytest.raises(IdempotencyConflictError):
        IngressService.process_frame_upload(
            db_session, session.id, "batch_shared_01", 0, different.getvalue(), "different"
        )

    # Verify frame is saved under configured Cloudinary or local STORAGE_DIR
    if frame.storage_path.startswith("http://") or frame.storage_path.startswith("https://"):
        assert "res.cloudinary.com" in frame.storage_path or "cloudinary" in frame.storage_path
        from app.services.storage_service import CloudinaryStorageService
        retrieved_bytes = CloudinaryStorageService.load_image_bytes(frame.storage_path)
        assert len(retrieved_bytes) > 0
    else:
        expected_storage_dir = Path(settings.STORAGE_DIR).resolve()
        actual_frame_path = Path(frame.storage_path).resolve()
        assert expected_storage_dir in actual_frame_path.parents or actual_frame_path.parent == expected_storage_dir
        assert os.path.exists(actual_frame_path)
        assert os.path.getsize(actual_frame_path) > 0


def test_worker_fails_gracefully_when_frame_storage_file_missing(db_session: Session, seed_data):
    """
    P0.6: Vision worker must detect missing shared volume files and raise
    descriptive FileNotFoundError for retryable queue handling.
    """
    faculty = seed_data["faculty"]
    offering = seed_data["offering"]

    session = AttendanceSession(
        offering_id=offering.id,
        faculty_id=faculty.id,
        state=SessionState.CAPTURING,
        planned_units=2,
    )
    db_session.add(session)
    db_session.flush()

    snapshot = RosterSnapshot(session_id=session.id, snapshot_version=1, total_eligible_students=0)
    db_session.add(snapshot)
    db_session.flush()

    missing_path = str(Path(settings.STORAGE_DIR).resolve() / "non_existent_frame_12345.jpg")
    frame = Frame(
        batch_id="batch_missing_01",
        frame_index=0,
        content_sha256="0" * 64,
        mime_type="image/jpeg",
        width=320,
        height=240,
        storage_path=missing_path,
        status="QUEUED",
    )
    db_session.add(frame)
    db_session.flush()

    job = VisionJob(
        job_type="FRAME_DETECTION",
        frame_id=frame.id,
        session_id=session.id,
        status="PENDING",
        idempotency_key="job_missing_test",
        correlation_id="corr_missing",
    )
    db_session.add(job)
    db_session.flush()

    from app.services.queue_service import QueueService
    worker = VisionWorker(worker_id="test_worker")
    [claimed] = QueueService.claim_jobs(db_session, worker_id="test_worker", limit=1)
    with pytest.raises(FileNotFoundError, match="Frame image not found at storage path"):
        worker.execute_job(db_session, claimed, claimed.lease_token)


def test_worker_discards_match_if_consent_changes_during_inference(db_session, seed_data, monkeypatch):
    from types import SimpleNamespace
    from sqlalchemy import select
    from app.domain.enums import EvidenceState
    from app.domain.models.capture import CaptureBatch, FaceEvidence
    from app.domain.models.session import SnapshotStudentItem
    from app.domain.models.student import EnrollmentProfile
    from app.services.consent_service import record_consent
    from app.services.queue_service import QueueService
    from app.services.storage_service import CloudinaryStorageService

    student, *_ = seed_data["students"]
    admin = seed_data["admin_user"]
    session = AttendanceSession(
        offering_id=seed_data["offering"].id, faculty_id=seed_data["faculty"].id,
        state=SessionState.CAPTURING, planned_units=1,
    )
    db_session.add(session)
    db_session.flush()
    batch = CaptureBatch(session_id=session.id)
    snapshot = RosterSnapshot(session_id=session.id, snapshot_version=1, total_eligible_students=1)
    db_session.add_all([batch, snapshot])
    db_session.flush()
    db_session.add(SnapshotStudentItem(
        snapshot_id=snapshot.id, student_id=student.id, full_name=student.full_name,
        roll_number=student.roll_number, cohort_id=student.cohort_id,
    ))
    frame = Frame(
        batch_id=batch.id, frame_index=0, content_sha256="0" * 64,
        width=128, height=128, storage_path="fixture", mime_type="image/png", status="QUEUED",
    )
    model_hash = "a" * 64
    db_session.add_all([frame, EnrollmentProfile(
        student_id=student.id, model_artifact_id=model_hash, embedding_namespace="fixture",
        embedding_dimension=2, vector_data=[1.0, 0.0],
    )])
    db_session.flush()
    db_session.add(VisionJob(
        job_type="FRAME_DETECTION", frame_id=frame.id, session_id=session.id,
        status="PENDING", idempotency_key="consent-change-job", correlation_id="consent-change",
    ))
    db_session.flush()
    image = io.BytesIO()
    Image.new("RGB", (128, 128)).save(image, format="PNG")
    monkeypatch.setattr(CloudinaryStorageService, "load_image_bytes", lambda _: image.getvalue())

    def match_then_withdraw(**kwargs):
        assert student.id in kwargs["enrolled_profiles"].student_ids
        record_consent(db_session, student.id, False, admin.id, "TEST_WITHDRAWAL")
        return SimpleNamespace(is_matched=True, student_id=student.id, similarity_score=1.0,
                               margin_to_second=0.5, reason_code="MATCH")

    worker = object.__new__(VisionWorker)
    worker.worker_id = "consent-check-worker"
    worker.detector = SimpleNamespace(detect_faces=lambda _: [
        SimpleNamespace(score=0.99, box=[0.1, 0.1, 0.9, 0.9], raw_face=None),
    ])
    worker.recognizer = SimpleNamespace(
        model_hash=model_hash, namespace="fixture", embedding_dim=2,
        assess_quality=lambda *args, **kwargs: SimpleNamespace(is_usable=True, score=1.0, reason_code="OK"),
        compute_embedding=lambda _: SimpleNamespace(vector=[1.0, 0.0], recognizer_model_hash=model_hash),
        search_exact_roster=match_then_withdraw,
    )
    worker.pad = SimpleNamespace(verify_liveness=lambda *args, **kwargs: SimpleNamespace(status="PASS"))
    [job] = QueueService.claim_jobs(db_session, worker.worker_id, limit=1)
    worker.execute_job(db_session, job, job.lease_token)
    evidence = db_session.scalars(select(FaceEvidence).where(FaceEvidence.frame_id == frame.id)).one()
    assert evidence.evidence_state == EvidenceState.UNKNOWN
    assert evidence.reason_code == "BIOMETRIC_CONSENT_WITHDRAWN"
    assert evidence.candidate_student_id is None and evidence.similarity_score is None
