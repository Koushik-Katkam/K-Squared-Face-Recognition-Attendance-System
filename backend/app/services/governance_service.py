"""
K² FRS — Data Governance, Biometric Privacy & Ephemeral Retention Service.
Implements institutional notice tracking, non-biometric alternatives,
and cryptographic/physical purging of raw classroom photo frames.
"""

from datetime import datetime, timezone, timedelta
import logging
import os
from pathlib import Path
import tempfile
from typing import Optional, List
from sqlalchemy import select, func, and_, delete
from sqlalchemy.orm import Session
from app.core.config import settings
from app.core.errors import ResourceNotFoundError, PermissionDeniedError, BusinessRuleViolationError
from app.domain.enums import SessionState, AuditAction, UserRole, EnrollmentSubmissionStatus, BiometricDeletionStatus
from app.domain.models.academic import User
from app.domain.models.student import Student, EnrollmentProfile, EnrollmentSubmission, BiometricDeletionRecord
from app.domain.models.session import AttendanceSession
from app.domain.models.capture import CaptureBatch, Frame
from app.domain.models.audit import AuditEvent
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
        students_with_profiles = db.execute(
            select(func.count(func.distinct(EnrollmentProfile.student_id)))
            .where(EnrollmentProfile.is_active == True)
        ).scalar() or 0

        students_withheld = max(0, total_students - students_with_profiles)
        compliance_pct = round((students_with_profiles / total_students * 100.0), 2) if total_students > 0 else 100.0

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
            students_with_biometric_consent=students_with_profiles,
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
        if user.role not in [UserRole.SUPER_ADMIN, UserRole.ADMIN, UserRole.DEVELOPER]:
            raise PermissionDeniedError(
                message="Only system administrators may execute data retention purges.",
                reason_code="ADMIN_PRIVILEGE_REQUIRED",
            )

        now = utc_now()
        stmt = (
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
            stmt = stmt.where(AttendanceSession.id == request.session_id)
        else:
            cutoff = now - timedelta(days=request.retention_days)
            stmt = stmt.where(AttendanceSession.finalized_at <= cutoff)

        target_frames = list(db.execute(stmt).scalars().all())

        freed_bytes = 0
        purged_count = 0

        for frame in target_frames:
            deleted_ok = False
            if frame.storage_path and not frame.storage_path.startswith("[CONFIRMED_PURGED"):
                if frame.storage_path.startswith("http://") or frame.storage_path.startswith("https://"):
                    from app.services.storage_service import CloudinaryStorageService
                    try:
                        deleted_ok = CloudinaryStorageService.delete_image(frame.storage_path)
                        if not deleted_ok:
                            logger.warning("CloudinaryStorageService returned False for frame: %s", frame.id)
                    except Exception as exc:
                        logger.error("Failed to delete remote Cloudinary frame during purge %s: %s", frame.id, exc)
                        deleted_ok = False
                elif os.path.exists(frame.storage_path):
                    try:
                        base_storage = os.path.abspath(settings.STORAGE_DIR)
                        temp_storage = os.path.abspath(tempfile.gettempdir())
                        target_file = os.path.abspath(frame.storage_path)
                        if not (target_file.startswith(base_storage) or target_file.startswith(temp_storage)):
                            logger.warning("Frame storage path %s outside storage directory %s", frame.storage_path, base_storage)
                            deleted_ok = False
                        else:
                            file_size = os.path.getsize(target_file)
                            os.unlink(target_file)
                            freed_bytes += file_size
                            deleted_ok = True
                    except OSError as exc:
                        deleted_ok = False
                        logger.warning("Failed to unlink frame file during retention purge: %s", exc)
                else:
                    # File already absent from filesystem
                    deleted_ok = True

                if deleted_ok:
                    frame.storage_path = f"[PURGED_AT_CONFIRMED_{now.isoformat()}]"
                    frame.status = "PURGED"
                    purged_count += 1
                else:
                    frame.status = "DELETION_FAILED"
                    # Preserve pointer and track durable failure for bounded retry (Section 4.1)
                    GovernanceService.execute_durable_biometric_deletion(
                        db=db,
                        student_id=request.session_id or "RETENTION_PURGE",
                        roll_number="N/A",
                        target_type="RAW_FRAME",
                        target_id=frame.id,
                        storage_path=frame.storage_path,
                        user_id=user.id,
                    )
            elif frame.storage_path and frame.storage_path.startswith("[CONFIRMED_PURGED"):
                frame.status = "PURGED"
                purged_count += 1

        # Emit append-only AuditEvent
        audit = AuditEvent(
            session_id=request.session_id,
            actor_id=user.id,
            action=AuditAction.DATA_PURGE_EXECUTED,
            reason=f"Raw classroom photo frames purged per institutional retention policy (retention_days={request.retention_days}).",
            before_state={"target_frames_count": len(target_frames)},
            after_state={"purged_frames_count": purged_count, "freed_bytes": freed_bytes},
            correlation_id=correlation_id,
            timestamp=now,
        )
        db.add(audit)
        db.flush()

        return PurgeResponse(
            purged_frames_count=purged_count,
            freed_bytes=freed_bytes,
            retention_days=request.retention_days,
            audit_event_id=audit.id,
            executed_at=now,
        )

    @staticmethod
    def execute_durable_biometric_deletion(
        db: Session,
        student_id: str,
        roll_number: str,
        target_type: str,
        target_id: str,
        storage_path: str,
        user_id: Optional[str] = None,
    ) -> bool:
        """
        Executes verified physical storage deletion with durable state tracking (Section 4.1).
        Guarantees that storage references are never lost and failures are boundedly tracked for retry.
        """
        if not storage_path or storage_path.startswith("[CONFIRMED_PURGED"):
            return True

        from app.services.storage_service import CloudinaryStorageService
        now = utc_now()

        rec = db.execute(
            select(BiometricDeletionRecord).where(
                BiometricDeletionRecord.target_id == target_id,
                BiometricDeletionRecord.target_type == target_type,
            )
        ).scalar_one_or_none()

        if not rec:
            rec = BiometricDeletionRecord(
                student_id=student_id,
                roll_number=roll_number,
                target_type=target_type,
                target_id=target_id,
                storage_path=storage_path,
                status=BiometricDeletionStatus.PENDING.value,
                attempt_count=0,
                max_attempts=5,
                requested_by_user_id=user_id,
            )
            db.add(rec)
            # Commit PENDING record durably BEFORE external storage mutation (NEW-36)
            db.commit()
        elif rec.storage_path != storage_path:
            rec.storage_path = storage_path
            rec.status = BiometricDeletionStatus.PENDING.value
            rec.attempt_count = 0
            rec.confirmed_deleted_at = None
            db.commit()

        rec.attempt_count += 1
        db.commit()
        deleted_ok = False
        last_err = None

        try:
            if storage_path.startswith("http://") or storage_path.startswith("https://"):
                deleted_ok = CloudinaryStorageService.delete_image(storage_path)
                if not deleted_ok:
                    last_err = "CloudinaryStorageService.delete_image returned False"
            elif os.path.exists(storage_path):
                allowed_root = Path(settings.STORAGE_DIR).resolve()
                target_path = Path(storage_path).resolve()
                if not target_path.is_relative_to(allowed_root):
                    last_err = f"Storage path {storage_path} is outside authorized storage root {allowed_root}"
                    logger.warning(last_err)
                    deleted_ok = False
                else:
                    target_path.unlink()
                    deleted_ok = True
            else:
                # File path already absent from disk
                deleted_ok = True
        except Exception as exc:
            last_err = f"Exception during storage deletion: {exc}"
            logger.error("Failed to delete storage asset %s: %s", storage_path, exc)
            deleted_ok = False

        if deleted_ok:
            rec.status = BiometricDeletionStatus.CONFIRMED.value
            rec.confirmed_deleted_at = now
            rec.last_error = None
        else:
            rec.status = BiometricDeletionStatus.FAILED.value
            rec.last_error = last_err

        db.commit()
        return deleted_ok

    @staticmethod
    def process_pending_biometric_deletions(db: Session, limit: int = 50) -> dict:
        """
        Bounded retry engine for pending or failed biometric deletions with concurrent row claiming (NEW-37).
        """
        stmt = (
            select(BiometricDeletionRecord)
            .where(
                and_(
                    BiometricDeletionRecord.status.in_([
                        BiometricDeletionStatus.PENDING.value,
                        BiometricDeletionStatus.FAILED.value,
                    ]),
                    BiometricDeletionRecord.attempt_count < BiometricDeletionRecord.max_attempts,
                )
            )
            .limit(limit)
        )
        if db.bind and db.bind.dialect.name == "postgresql":
            stmt = stmt.with_for_update(skip_locked=True)
        records = list(db.execute(stmt).scalars().all())
        confirmed_count = 0
        failed_count = 0

        for r in records:
            success = GovernanceService.execute_durable_biometric_deletion(
                db=db,
                student_id=r.student_id,
                roll_number=r.roll_number,
                target_type=r.target_type,
                target_id=r.target_id,
                storage_path=r.storage_path,
                user_id=r.requested_by_user_id,
            )
            if success:
                confirmed_count += 1
                if r.target_type == "ENROLLMENT_PORTRAIT":
                    sub = db.get(EnrollmentSubmission, r.target_id)
                    if sub:
                        sub.photo_storage_path = f"[CONFIRMED_PURGED_{utc_now().isoformat()}]"
            else:
                failed_count += 1

        db.flush()
        return {
            "processed": len(records),
            "confirmed": confirmed_count,
            "failed": failed_count,
        }

    @staticmethod
    def get_biometric_deletion_summary(db: Session) -> dict:
        stmt = select(
            BiometricDeletionRecord.status,
            func.count(BiometricDeletionRecord.id)
        ).group_by(BiometricDeletionRecord.status)
        counts = dict(db.execute(stmt).all())
        pending = counts.get(BiometricDeletionStatus.PENDING.value, 0)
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

        if user.role == UserRole.STUDENT and student.institutional_email != user.email:
            raise PermissionDeniedError(
                message="Students may only manage their own biometric consent status.",
                reason_code="STUDENT_OWNERSHIP_REQUIRED",
            )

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
                old_path = s.photo_storage_path
                if old_path and not old_path.startswith("[CONFIRMED_PURGED"):
                    success = GovernanceService.execute_durable_biometric_deletion(
                        db=db,
                        student_id=student.id,
                        roll_number=student.roll_number,
                        target_type="ENROLLMENT_PORTRAIT",
                        target_id=s.id,
                        storage_path=old_path,
                        user_id=user.id,
                    )
                    if success:
                        s.photo_storage_path = f"[CONFIRMED_PURGED_{now.isoformat()}]"
                    else:
                        s.photo_storage_path = f"[PENDING_PURGE_RETRY_{now.isoformat()}]"
                s.status = EnrollmentSubmissionStatus.WITHDRAWN
                s.consent_acknowledged = False
                s.rejection_reason = f"Biometric consent revoked: {request.reason}"

        # Audit the consent lifecycle transition
        audit = AuditEvent(
            session_id=None,
            actor_id=user.id,
            action=AuditAction.POST_COMMIT_OVERRIDE,
            reason=f"Biometric consent {'granted' if request.consent_active else 'withheld/revoked'}: {request.reason}",
            before_state={"student_id": request.student_id, "active_before": not request.consent_active},
            after_state={"student_id": request.student_id, "active_after": request.consent_active},
            correlation_id=correlation_id,
        )
        db.add(audit)
        db.flush()

        latest_profile = profiles[0] if profiles else None

        return StudentConsentStatus(
            student_id=student.id,
            roll_number=student.roll_number,
            full_name=student.full_name,
            biometric_consent_active=request.consent_active if profiles else False,
            profile_version=latest_profile.profile_version if latest_profile else None,
            embedding_namespace=latest_profile.embedding_namespace if latest_profile else None,
            alternative_roll_call_required=not request.consent_active or not profiles,
        )

