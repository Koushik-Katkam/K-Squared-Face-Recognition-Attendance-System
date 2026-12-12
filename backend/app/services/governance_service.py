"""
K² FRS — Data Governance, Biometric Privacy & Ephemeral Retention Service.
Implements institutional notice tracking, non-biometric alternatives,
and cryptographic/physical purging of raw classroom photo frames.
"""

from datetime import datetime, timezone, timedelta
import logging
import os
from pathlib import Path
import uuid
from typing import Optional, List
from sqlalchemy import select, func, and_, or_, update
from sqlalchemy.orm import Session
from app.core.config import settings
from app.core.errors import ResourceNotFoundError, PermissionDeniedError, BusinessRuleViolationError
from app.domain.enums import SessionState, AuditAction, UserRole, EnrollmentSubmissionStatus, BiometricDeletionStatus
from app.domain.models.academic import User
from app.domain.models.student import Student, EnrollmentProfile, EnrollmentSubmission, BiometricDeletionRecord
from app.domain.models.session import AttendanceSession
from app.domain.models.capture import CaptureBatch, Frame
from app.domain.models.audit import AuditEvent
from app.services.consent_service import consenting_students, lock_consent_revisions, record_consent
from app.schemas.governance import (
    PurgeRequest,
    PurgeResponse,
    StudentConsentStatus,
    ConsentToggleRequest,
    GovernanceSummaryResponse,
)


logger = logging.getLogger(__name__)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class GovernanceService:

    @staticmethod
    def get_governance_summary(db: Session) -> GovernanceSummaryResponse:
        """
        Calculates institutional biometric compliance metrics, raw frame disk usage,
        and data retention purge telemetry.
        """
        # 1. Student Consent Metrics
        total_students = db.execute(select(func.count(Student.id))).scalar() or 0
        students_with_consent = db.execute(
            select(func.count()).select_from(consenting_students().subquery())
        ).scalar() or 0

        students_withheld = max(0, total_students - students_with_consent)
        compliance_pct = round((students_with_consent / total_students * 100.0), 2) if total_students > 0 else 100.0

        # 2. Frame Storage & Purge Metrics
        total_frames = db.execute(select(func.count(Frame.id))).scalar() or 0
        purged_frames = db.execute(
            select(func.count(Frame.id)).where(Frame.status == "PURGED")
        ).scalar() or 0
        active_unpurged = total_frames - purged_frames

        # Compute disk usage of active frame files
        frames = db.execute(
            select(Frame.storage_path).where(Frame.status != "PURGED")
        ).scalars().all()

        total_bytes = 0
        for path in frames:
            if path and not path.startswith("[PURGED") and os.path.exists(path):
                try:
                    total_bytes += os.path.getsize(path)
                except OSError as exc:
                    logger.warning("Failed to stat frame file size during governance summary: %s", exc)

        return GovernanceSummaryResponse(
            total_students=total_students,
            students_with_biometric_consent=students_with_consent,
            students_withheld_consent=students_withheld,
            consent_compliance_percentage=compliance_pct,
            total_captured_frames=total_frames,
            active_unpurged_frames=active_unpurged,
            purged_frames=purged_frames,
            disk_usage_bytes=total_bytes,
            disk_usage_mb=round(total_bytes / (1024 * 1024), 2),
            retention_policy_days=7,
        )

    @staticmethod
    def purge_raw_frames(
        db: Session,
        request: PurgeRequest,
        user: User,
        correlation_id: str,
    ) -> PurgeResponse:
        """
        Executes raw frame cryptographic/physical purging for finalized attendance sessions.
        Enforces:
        1. Only administrators can trigger raw frame retention purging.
        2. Never purges unfinalized sessions (IN_REVIEW, CAPTURING, PROCESSING).
        3. Removes physical image files from disk.
        4. Updates Frame status to PURGED and records audit trail.
        """
        if user.role not in [UserRole.SUPER_ADMIN, UserRole.ADMIN]:
            raise PermissionDeniedError(
                message="Only system administrators may execute data retention purges.",
                reason_code="ADMIN_PRIVILEGE_REQUIRED",
            )

        now = utc_now()
        base_stmt = (
            select(Frame)
            .join(CaptureBatch, CaptureBatch.id == Frame.batch_id)
            .join(AttendanceSession, AttendanceSession.id == CaptureBatch.session_id)
            .where(
                and_(
                    AttendanceSession.state == SessionState.FINALIZED,
                    Frame.status != "PURGED",
                )
            )
        )

        if request.session_id:
            base_stmt = base_stmt.where(AttendanceSession.id == request.session_id)
        else:
            cutoff = now - timedelta(days=request.retention_days)
            base_stmt = base_stmt.where(AttendanceSession.finalized_at <= cutoff)

        # Batched purge: never lock every eligible frame (an unbounded set on a
        # large deployment) in one transaction, and never query per frame.
        # Each batch locks at most 200 rows (SKIP LOCKED so concurrent purge
        # runs / the hourly worker sweep do not block each other), resolves
        # existing deletion intents with one IN query, commits durable
        # locators, then processes storage deletions before the next batch.
        # Frames attempted in this call are excluded from later batches, so a
        # deletion that fails stays DELETION_FAILED for the NEXT purge call
        # (previous semantics) instead of looping forever here.
        _PURGE_BATCH = 200
        attempted_ids: set = set()
        total_target_frames = 0
        result = {"confirmed": 0, "freed_bytes": 0}
        while True:
            stmt = (
                base_stmt.where(Frame.id.not_in(attempted_ids))
                .order_by(Frame.id)
                .limit(_PURGE_BATCH)
                .with_for_update(of=Frame, skip_locked=True)
            )
            batch_frames = list(db.scalars(stmt).all())
            if not batch_frames:
                break
            total_target_frames += len(batch_frames)
            attempted_ids.update(f.id for f in batch_frames)

            pending_frames = [
                f for f in batch_frames if f.status in ("DELETION_PENDING", "DELETION_FAILED")
            ]
            existing_by_key = {}
            if pending_frames:
                for rec_id, target_id, path in db.execute(
                    select(
                        BiometricDeletionRecord.id,
                        BiometricDeletionRecord.target_id,
                        BiometricDeletionRecord.storage_path,
                    ).where(
                        BiometricDeletionRecord.target_type == "RAW_FRAME",
                        BiometricDeletionRecord.target_id.in_([f.id for f in pending_frames]),
                    )
                ).all():
                    existing_by_key.setdefault((target_id, path), rec_id)

            record_ids: List[str] = []
            new_records: List[BiometricDeletionRecord] = []
            for frame in batch_frames:
                existing = existing_by_key.get((frame.id, frame.storage_path))
                if existing:
                    record_ids.append(existing)
                    continue
                record = BiometricDeletionRecord(
                    target_type="RAW_FRAME", target_id=frame.id, storage_path=frame.storage_path,
                    roll_number="N/A", requested_by_user_id=user.id,
                )
                new_records.append(record)
                frame.status = "DELETION_PENDING"
            db.add_all(new_records)
            db.flush()
            record_ids.extend(r.id for r in new_records)

            # Commit the request and its durable locators first so a process
            # crash leaves every asset recoverable.
            db.commit()
            batch_result = GovernanceService.process_pending_biometric_deletions(
                db, limit=len(record_ids), record_ids=record_ids,
            )
            result["confirmed"] += batch_result["confirmed"]
            result["freed_bytes"] += batch_result["freed_bytes"]
            if len(batch_frames) < _PURGE_BATCH:
                break
        # Emit append-only AuditEvent
        audit = AuditEvent(
            session_id=request.session_id,
            actor_id=user.id,
            action=AuditAction.DATA_PURGE_EXECUTED,
            reason=f"Raw classroom photo frame deletion processed per institutional retention policy (retention_days={request.retention_days}).",
            before_state={"target_frames_count": total_target_frames},
            after_state={"purged_frames_count": result["confirmed"], "freed_bytes": result["freed_bytes"]},
            correlation_id=correlation_id,
            timestamp=now,
        )
        db.add(audit)
        db.flush()

        return PurgeResponse(
            purged_frames_count=result["confirmed"],
            freed_bytes=result["freed_bytes"],
            retention_days=request.retention_days,
            audit_event_id=audit.id,
            executed_at=now,
        )

    @staticmethod
    def _safe_unlink_within_storage_root(storage_path: str) -> tuple[bool, int, Optional[str]]:
        """
        Safely unlinks a local storage artifact strictly contained within settings.STORAGE_DIR.
        Rejects path traversals and external directories before touching disk (NEW-55).
        """
        try:
            allowed_root = Path(settings.STORAGE_DIR).resolve()
            target_path = Path(storage_path).resolve()
            if not target_path.is_relative_to(allowed_root):
                msg = "Deletion locator is outside the authorized storage root"
                logger.warning(msg)
                return False, 0, msg
            if target_path.exists():
                file_size = target_path.stat().st_size
                target_path.unlink()
                return True, file_size, None
            return True, 0, None
        except OSError as exc:
            msg = f"Local storage deletion failed ({type(exc).__name__})"
            logger.error(msg)
            return False, 0, msg

    @staticmethod
    def _perform_physical_storage_deletion(storage_path: str) -> tuple[bool, int, Optional[str]]:
        """Executes physical deletion against remote Cloudinary URLs or local STORAGE_DIR assets."""
        if not storage_path or storage_path.startswith(("[CONFIRMED_PURGED", "[PURGED_", "[PENDING_PURGE")):
            return False, 0, "Missing original storage locator"

        if storage_path.startswith("http://") or storage_path.startswith("https://"):
            from app.services.storage_service import CloudinaryStorageService
            try:
                deleted_ok = CloudinaryStorageService.delete_image(storage_path)
                if not deleted_ok:
                    return False, 0, "CloudinaryStorageService.delete_image returned False"
                return True, 0, None
            except Exception as exc:
                msg = f"Remote storage deletion failed ({type(exc).__name__})"
                logger.error(msg)
                return False, 0, msg

        return GovernanceService._safe_unlink_within_storage_root(storage_path)

    @staticmethod
    def queue_portrait_deletion(db: Session, submission: EnrollmentSubmission, student: Student, user: Optional[User]) -> None:
        """Persist the asset locator with the withdrawal. Only the worker contacts storage."""
        db.refresh(submission, attribute_names=["photo_storage_path"], with_for_update=True)
        path = submission.photo_storage_path
        if not path or path.startswith(("[CONFIRMED_PURGED", "[PENDING_PURGE")):
            return
        record = BiometricDeletionRecord(
            student_id=student.id, roll_number=student.roll_number, target_type="ENROLLMENT_PORTRAIT",
            target_id=submission.id, storage_path=path, requested_by_user_id=user.id if user else None,
        )
        db.add(record)
        db.flush([record])
        submission.photo_storage_path = f"[PENDING_PURGE_{record.id}]"

    @staticmethod
    def process_pending_biometric_deletions(
        db: Session, limit: int = 50, *, record_ids: Optional[List[str]] = None,
    ) -> dict:
        """Commit claims before I/O; compare-and-set the claim token before recording its outcome."""
        rec = BiometricDeletionRecord
        now = utc_now()
        stale = and_(rec.status == "CLAIMED", rec.updated_at <= now - timedelta(minutes=5))
        # A crash on the final attempt leaves an uncertain external outcome.
        # Keep the locator for investigation rather than invent a confirmation.
        exhausted = update(rec).where(stale, rec.attempt_count >= rec.max_attempts)
        available = and_(rec.attempt_count < rec.max_attempts,
                         or_(rec.status.in_(["PENDING", "FAILED"]), stale))
        stmt = select(rec).where(available).order_by(rec.created_at, rec.id)
        if record_ids is not None:
            stmt = stmt.where(rec.id.in_(record_ids))
            exhausted = exhausted.where(rec.id.in_(record_ids))
        db.execute(exhausted.values(status="FAILED", claim_token=None,
                                    last_error="Final claim expired before deletion was confirmed.")
                   .execution_options(synchronize_session="fetch"))

        records = db.scalars(stmt.limit(max(0, limit)).with_for_update(skip_locked=True)
                             .execution_options(populate_existing=True)).all()
        claims = []
        for job in records:
            token = str(uuid.uuid4())
            claimed = db.execute(update(rec).where(rec.id == job.id, available).values(
                status="CLAIMED", claim_token=token, attempt_count=rec.attempt_count + 1, updated_at=now,
            ).execution_options(synchronize_session="fetch"))
            if claimed.rowcount == 1:
                claims.append((job.id, token, job.target_type, job.target_id, job.storage_path))
        db.commit()

        result = {"processed": len(claims), "confirmed": 0, "failed": 0, "freed_bytes": 0}
        for job_id, token, kind, target_id, path in claims:
            ok, freed, error = GovernanceService._perform_physical_storage_deletion(path)
            finished = utc_now()
            recorded = db.execute(update(rec).where(
                rec.id == job_id, rec.status == "CLAIMED", rec.claim_token == token,
                rec.updated_at > finished - timedelta(minutes=5),
            ).values(status="CONFIRMED" if ok else "FAILED", claim_token=None,
                     confirmed_deleted_at=finished if ok else None,
                     last_error=None if ok else str(error)[:500], updated_at=finished)
                .execution_options(synchronize_session="fetch"))
            if recorded.rowcount != 1:
                db.rollback()
                continue

            if kind == "RAW_FRAME":
                values = {"status": "DELETION_FAILED"}
                if ok:
                    values = {"status": "PURGED", "storage_path": f"[PURGED_AT_CONFIRMED_{finished.isoformat()}]"}
                db.execute(update(Frame).where(Frame.id == target_id, Frame.storage_path == path).values(**values))
            elif ok and kind == "ENROLLMENT_PORTRAIT":
                # Old pending markers predate tokenized deletion. New markers bind
                # to one job so replacing a portrait never clears the new pointer.
                db.execute(update(EnrollmentSubmission).execution_options(synchronize_session=False).where(
                    EnrollmentSubmission.id == target_id,
                    or_(EnrollmentSubmission.photo_storage_path.in_([path, f"[PENDING_PURGE_{job_id}]"]),
                        EnrollmentSubmission.photo_storage_path.startswith("[PENDING_PURGE_RETRY_",
                                                                           autoescape=True)),
                ).values(photo_storage_path=f"[CONFIRMED_PURGED_{finished.isoformat()}]"))
            db.commit()
            result["confirmed" if ok else "failed"] += 1
            if ok:
                result["freed_bytes"] += freed
        return result

    @staticmethod
    def get_biometric_deletion_summary(db: Session) -> dict:
        stmt = select(
            BiometricDeletionRecord.status,
            func.count(BiometricDeletionRecord.id)
        ).group_by(BiometricDeletionRecord.status)
        counts = dict(db.execute(stmt).all())
        pending = counts.get(BiometricDeletionStatus.PENDING.value, 0) + counts.get("CLAIMED", 0)
        confirmed = counts.get(BiometricDeletionStatus.CONFIRMED.value, 0)
        failed = counts.get(BiometricDeletionStatus.FAILED.value, 0)
        return {
            "pending_count": pending,
            "confirmed_count": confirmed,
            "failed_count": failed,
            "total_records": sum(counts.values()),
        }

    @staticmethod
    def toggle_student_biometric_consent(
        db: Session,
        request: ConsentToggleRequest,
        user: User,
        correlation_id: str,
    ) -> StudentConsentStatus:
        """
        Updates student biometric consent status. When consent is deactivated,
        their enrollment profiles are set to inactive, requiring manual non-biometric
        roll-call alternatives during review.
        """
        if user.role not in [UserRole.SUPER_ADMIN, UserRole.ADMIN, UserRole.FACULTY, UserRole.STUDENT]:
            raise PermissionDeniedError(
                message="Authorized institutional coordinator or administrator required.",
                reason_code="INSUFFICIENT_PERMISSIONS",
            )

        student = db.get(Student, request.student_id)
        if not student:
            raise ResourceNotFoundError("Student", request.student_id)

        now = utc_now()

        if user.role == UserRole.STUDENT:
            owns_record = (user.student_id == student.id if user.student_id else
                           bool(user.email and student.institutional_email == user.email))
            if not owns_record:
                raise PermissionDeniedError(
                    message="Students may only manage their own biometric consent status.",
                    reason_code="STUDENT_OWNERSHIP_REQUIRED",
                )

        if user.role in (UserRole.ADMIN, UserRole.FACULTY) and (
            not user.department_id or student.cohort.department_id != user.department_id
        ):
            raise PermissionDeniedError(message="Consent is outside your department.", reason_code="DEPARTMENT_ACCESS_RESTRICTED")
        lock_consent_revisions(db, {student.id}, exclusive=True)
        db.execute(select(Student.id).where(Student.id == student.id).with_for_update()).scalar_one()
        profiles_stmt = select(EnrollmentProfile).where(
            EnrollmentProfile.student_id == request.student_id
        )
        profiles = list(db.execute(profiles_stmt).scalars().all())

        if request.consent_active:
            # Cannot reactivate previously revoked consent if vectors were wiped without new enrollment
            for p in profiles:
                if not p.vector_data:
                    raise BusinessRuleViolationError(
                        message="Cannot activate biometric consent without an approved biometric enrollment. Student biometric vectors were wiped upon revocation and require new verified submission.",
                        reason_code="ENROLLMENT_REQUIRED_FOR_CONSENT",
                    )
            for p in profiles:
                p.is_active = True
        else:
            # Physical biometric coordinate erasure & durable purge pipeline (PRIV-16, Section 4.1)
            for p in profiles:
                p.is_active = False
                p.vector_data = []

            subs = list(db.execute(select(EnrollmentSubmission).where(EnrollmentSubmission.roll_number == student.roll_number)).scalars().all())
            for s in subs:
                GovernanceService.queue_portrait_deletion(db, s, student, user)
                s.status = EnrollmentSubmissionStatus.WITHDRAWN
                s.consent_acknowledged = False
                s.rejection_reason = f"Biometric consent revoked: {request.reason}"

        consent = record_consent(db, student.id, request.consent_active, user.id, "CONSENT_TOGGLE")

        # Audit the consent lifecycle transition
        audit = AuditEvent(
            session_id=None,
            actor_id=user.id,
            action=AuditAction.POST_COMMIT_OVERRIDE,
            reason=f"Biometric consent {'granted' if request.consent_active else 'withheld/revoked'}: {request.reason}",
            before_state={"student_id": request.student_id, "previous_consent_revision": consent.revision - 1},
            after_state={"student_id": request.student_id, "active_after": request.consent_active, "consent_revision": consent.revision},
            correlation_id=correlation_id,
        )
        db.add(audit)
        db.flush()
        from app.worker.adapters.recognizer_adapter import RecognizerAdapter
        RecognizerAdapter.invalidate_gallery_cache()

        latest_profile = profiles[0] if profiles else None

        return StudentConsentStatus(
            student_id=student.id,
            roll_number=student.roll_number,
            full_name=student.full_name,
            biometric_consent_active=consent.granted,
            profile_version=latest_profile.profile_version if latest_profile else None,
            embedding_namespace=latest_profile.embedding_namespace if latest_profile else None,
            alternative_roll_call_required=not request.consent_active or not profiles,
        )

