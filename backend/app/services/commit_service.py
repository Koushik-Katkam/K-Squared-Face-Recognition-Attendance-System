"""
K² FRS — Atomic Attendance Commit & Idempotency Receipt Service.
Executes an ACID transaction binding student-unit attendance records,
durable receipts, and append-only audit events.
"""

from datetime import datetime, timezone
import hashlib
import hmac
import json
import uuid
from sqlalchemy import select, and_, func
from sqlalchemy.orm import selectinload, Session
from app.core.config import settings
from app.core.errors import (
    PermissionDeniedError,
    ResourceNotFoundError,
    StateTransitionError,
    IdempotencyConflictError,
)
from app.domain.enums import SessionState, UnitStatus, AuditAction, AttendanceStatus, UserRole
from app.domain.models.academic import User, Faculty
from app.domain.models.session import AttendanceSession, AttendanceUnit, RosterSnapshot, SnapshotStudentItem
from app.domain.models.attendance import AttendanceRecord
from app.domain.models.audit import CommitReceipt, AuditEvent
from app.schemas.attendance import (
    AttendanceCommitRequest,
    CommitReceiptResponse,
    AttendanceCorrectionRequest,
    AttendanceCorrectionResponse,
    ReceiptVerificationResponse,
)
from app.schemas.events import EventMessage, RealtimeEventType
from app.services.event_broadcaster import broadcaster


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class CommitService:

    @staticmethod
    def compute_decisions_digest(rows) -> str:
        """Computes a canonical SHA-256 digest over all finalized (unit_id, student_id, status) rows."""
        normalized = sorted(
            (
                str(unit_id),
                str(student_id),
                status.value if hasattr(status, "value") else str(status),
            )
            for unit_id, student_id, status in rows
        )
        return hashlib.sha256(json.dumps(normalized, separators=(",", ":")).encode("utf-8")).hexdigest()

    @staticmethod
    def compute_session_decisions_digest(db: Session, session_id: str) -> str:
        rows = db.execute(
            select(AttendanceRecord.unit_id, AttendanceRecord.student_id, AttendanceRecord.status)
            .where(AttendanceRecord.session_id == session_id)
        ).all()
        return CommitService.compute_decisions_digest(rows)

    @staticmethod
    def _receipt_signing_secret() -> bytes:
        """Returns dedicated RECEIPT_SIGNING_KEY or domain-separated HMAC key distinct from JWT signing."""
        explicit_key = settings.RECEIPT_SIGNING_KEY.get_secret_value().strip()
        if explicit_key:
            return explicit_key.encode("utf-8")
        return hmac.new(
            settings.SECRET_KEY.encode("utf-8"),
            b"k2-frs-receipt-signing-domain-v2",
            hashlib.sha256,
        ).digest()

    @staticmethod
    def compute_receipt_payload(
        session_id: str,
        idempotency_key: str,
        user_id: str,
        total_conducted: int,
        total_present: int,
        total_absent: int,
        committed_at: datetime,
        receipt_version: int = 1,
        parent_receipt_id: str | None = None,
        decisions_digest: str | None = None,
    ) -> dict:
        normalized_ts = (
            committed_at.astimezone(timezone.utc)
            if committed_at.tzinfo is not None
            else committed_at.replace(tzinfo=timezone.utc)
        )
        payload = {
            "session_id": session_id,
            "idempotency_key": idempotency_key,
            "user_id": user_id,
            "total_conducted": total_conducted,
            "total_present": total_present,
            "total_absent": total_absent,
            "timestamp": normalized_ts.isoformat(),
        }
        if decisions_digest is not None:
            payload["decisions_digest"] = decisions_digest
        if receipt_version > 1 or parent_receipt_id is not None:
            payload["receipt_version"] = receipt_version
            payload["parent_receipt_id"] = parent_receipt_id
        return payload

    @staticmethod
    def compute_receipt_signature(payload: dict, *, key: bytes | None = None) -> str:
        """Computes authoritative server HMAC-SHA256 signature for commit receipts."""
        canonical_bytes = json.dumps(payload, sort_keys=True).encode("utf-8")
        signing_key = key if key is not None else CommitService._receipt_signing_secret()
        return hmac.new(signing_key, canonical_bytes, hashlib.sha256).hexdigest()

    @staticmethod
    def commit_session_attendance(
        db: Session,
        session_id: str,
        user_id: str,
        faculty_id: str,
        request: AttendanceCommitRequest,
        correlation_id: str,
    ) -> CommitReceipt:
        """
        Executes atomic ACID commit of finalized per-unit attendance.
        1. Validates session existence & faculty authorization (IDOR safe).
        2. Checks idempotency.
        3. Enforces session state (must be IN_REVIEW).
        4. Validates decisions against immutable roster snapshot and ensures tuple uniqueness.
        5. Persists attendance rows per student per conducted unit.
        6. Issues durable cryptographically anchored receipt.
        7. Emits append-only audit event.
        """
        decisions = sorted(
            (decision.model_dump(mode="json") for decision in request.decisions),
            key=lambda decision: (decision["student_id"], decision["unit_index"]),
        )
        request_hash = hashlib.sha256(json.dumps({
            "conducted_units": request.conducted_unit_indices,
            "decisions": decisions,
        }, sort_keys=True).encode("utf-8")).hexdigest()

        # Serialize callers before the first receipt lookup. Concurrent retries
        # then observe the committed receipt in PostgreSQL READ COMMITTED.
        if db.get_bind().dialect.name == "postgresql":
            db.execute(select(func.pg_advisory_xact_lock(16309, func.hashtext(request.idempotency_key))))
        db.execute(select(AttendanceSession.id).where(
            AttendanceSession.id == session_id
        ).with_for_update())

        # 1. Idempotency Check
        receipt_stmt = select(CommitReceipt).where(
            CommitReceipt.idempotency_key == request.idempotency_key
        )
        existing_receipt = db.execute(receipt_stmt).scalar_one_or_none()
        if existing_receipt:
            if existing_receipt.session_id != session_id:
                raise IdempotencyConflictError(
                    key=request.idempotency_key,
                    message="Idempotency key was previously used for a different session.",
                )
            # Replay authorization guard: verify caller is the conducting faculty owner
            session_owner_stmt = select(AttendanceSession.faculty_id).where(AttendanceSession.id == session_id)
            owner_faculty_id = db.execute(session_owner_stmt).scalar_one_or_none()
            if owner_faculty_id != faculty_id:
                raise PermissionDeniedError(
                    message="Only the conducting faculty member may access this commit receipt.",
                    reason_code="FACULTY_MISMATCH",
                )
            commit_event = db.scalar(select(AuditEvent).where(
                AuditEvent.session_id == session_id,
                AuditEvent.action == AuditAction.ATTENDANCE_COMMITTED,
            ).limit(1))
            recorded_hash = ((commit_event.after_state or {}).get("request_hash")
                             if commit_event else None)
            if existing_receipt.receipt_version != 1 or (recorded_hash and recorded_hash != request_hash):
                raise IdempotencyConflictError(
                    key=request.idempotency_key,
                    message="Idempotency key was previously used with a different attendance request.",
                )
            return existing_receipt

        # 2. Fetch session and validate faculty ownership for new commit
        session_stmt = (
            select(AttendanceSession)
            .options(
                selectinload(AttendanceSession.units),
                selectinload(AttendanceSession.snapshot).selectinload(RosterSnapshot.items),
            )
            .where(AttendanceSession.id == session_id)
            .execution_options(populate_existing=True)
        )
        session = db.execute(session_stmt).scalar_one_or_none()
        if not session:
            raise ResourceNotFoundError("AttendanceSession", session_id)

        if session.faculty_id != faculty_id:
            raise PermissionDeniedError(
                message="Only the conducting faculty member may commit attendance for this session.",
                reason_code="FACULTY_MISMATCH",
            )

        from app.services.academic_service import AcademicService
        AcademicService.verify_faculty_assignment(
            db=db,
            faculty_id=faculty_id,
            offering_id=session.offering_id,
            class_group_id=session.class_group_id,
            check_date=session.session_date,
            slot_id=session.slot_id,
        )

        AcademicService.require_open_term(db, session.offering_id)

        if session.slot_id:
            from app.services.session_service import SessionService
            SessionService.resolve_scheduled_slot(db, faculty_id, session.offering_id, session.session_date, session.slot_id)

        # 3. State Machine Guardrail
        current_state_str = session.state.value if hasattr(session.state, "value") else str(session.state)
        finalized_val = SessionState.FINALIZED.value if hasattr(SessionState.FINALIZED, "value") else str(SessionState.FINALIZED)
        in_review_val = SessionState.IN_REVIEW.value if hasattr(SessionState.IN_REVIEW, "value") else str(SessionState.IN_REVIEW)

        if current_state_str == finalized_val:
            raise StateTransitionError(
                message="Attendance for this session has already been finalized.",
                current_state=current_state_str,
                attempted_state="FINALIZED",
                reason_code="SESSION_ALREADY_FINALIZED",
            )

        if current_state_str != in_review_val:
            raise StateTransitionError(
                message=f"Session must be in IN_REVIEW state before attendance can be committed (current: {current_state_str}).",
                current_state=current_state_str,
                attempted_state="FINALIZED",
                reason_code="ILLEGAL_STATE_TRANSITION",
            )

        # 4. Resolve units mapping & validate roster snapshot membership
        unit_map = {u.unit_index: u for u in session.units}
        for u_idx in request.conducted_unit_indices:
            if u_idx not in unit_map:
                raise ValueError(f"Conducted unit index {u_idx} was not planned in session {session_id}")

        # LED-01: Session must have an authoritative frozen roster snapshot with eligible students
        if not session.snapshot or not session.snapshot.items:
            raise ValueError(
                f"Session {session_id} cannot be committed without a frozen roster snapshot containing eligible students."
            )
        eligible_student_ids = {item.student_id for item in session.snapshot.items}

        seen_decisions = set()
        total_present = 0
        total_absent = 0
        records_to_add = []

        for decision in request.decisions:
            if decision.unit_index not in request.conducted_unit_indices:
                continue

            # Verify student belongs to frozen roster snapshot
            if decision.student_id not in eligible_student_ids:
                raise ValueError(
                    f"Student {decision.student_id} is not present in the frozen roster snapshot for session {session_id}"
                )

            # Prevent duplicate student-unit tuples
            decision_key = (decision.student_id, decision.unit_index)
            if decision_key in seen_decisions:
                raise ValueError(
                    f"Duplicate attendance decision for student {decision.student_id} in unit {decision.unit_index}"
                )
            seen_decisions.add(decision_key)

            unit_entity = unit_map[decision.unit_index]
            rec = AttendanceRecord(
                session_id=session.id,
                unit_id=unit_entity.id,
                student_id=decision.student_id,
                status=decision.status,
                finalized_by_user_id=user_id,
                reason_code=decision.reason_code,
                source_evidence_id=decision.source_evidence_id,
            )
            records_to_add.append(rec)
            if decision.status == AttendanceStatus.PRESENT_CONFIRMED:
                total_present += 1
            elif decision.status == AttendanceStatus.ABSENT_CONFIRMED:
                total_absent += 1
            # Note: EXCUSED is strictly not counted in total_absent

        # Invariant FR-08: Decision Matrix Completeness
        # Cartesian product of eligible_student_ids x conducted_unit_indices must be fully decided
        if eligible_student_ids and request.conducted_unit_indices:
            expected_pairs = {
                (student_id, unit_idx)
                for student_id in eligible_student_ids
                for unit_idx in request.conducted_unit_indices
            }
            missing_pairs = expected_pairs - seen_decisions
            if missing_pairs:
                missing_students_count = len({s for s, _ in missing_pairs})
                raise ValueError(
                    f"Incomplete attendance decision matrix. Missing decisions for {len(missing_pairs)} student-unit "
                    f"combinations ({missing_students_count} students affected across {len(request.conducted_unit_indices)} conducted units). "
                    "Every eligible student in the frozen roster snapshot must have an explicit status confirmed for every conducted unit."
                )

        db.add_all(records_to_add)

        # Update unit states
        for u in session.units:
            if u.unit_index in request.conducted_unit_indices:
                u.is_conducted = True
                u.status = UnitStatus.COMMITTED
            else:
                u.is_conducted = False
                u.status = UnitStatus.NOT_CONDUCTED

        # Update session state
        session.state = SessionState.FINALIZED
        session.finalized_at = utc_now()

        # 5. Build Receipt Signature and canonical decision matrix digest
        decisions_digest = CommitService.compute_decisions_digest(
            (rec.unit_id, rec.student_id, rec.status) for rec in records_to_add
        )
        receipt_payload = CommitService.compute_receipt_payload(
            session_id=session_id,
            idempotency_key=request.idempotency_key,
            user_id=user_id,
            total_conducted=len(request.conducted_unit_indices),
            total_present=total_present,
            total_absent=total_absent,
            committed_at=session.finalized_at,
            receipt_version=1,
            parent_receipt_id=None,
        )
        receipt_hash = CommitService.compute_receipt_signature(receipt_payload)

        receipt = CommitReceipt(
            session_id=session_id,
            idempotency_key=request.idempotency_key,
            committed_by_user_id=user_id,
            total_conducted_units=len(request.conducted_unit_indices),
            total_present_records=total_present,
            total_absent_records=total_absent,
            receipt_hash=receipt_hash,
            receipt_version=1,
            parent_receipt_id=None,
            model_version=getattr(session, "model_version", "yunet_2023mar_sface_2021dec") or "yunet_2023mar_sface_2021dec",
            calibration_threshold=getattr(session, "calibration_threshold", 0.363) or 0.363,
            committed_at=session.finalized_at,
        )
        db.add(receipt)

        # 6. Append-only Audit Event
        audit = AuditEvent(
            session_id=session_id,
            actor_id=user_id,
            action=AuditAction.ATTENDANCE_COMMITTED,
            reason="Faculty explicitly confirmed and committed instructional unit attendance.",
            before_state={"state": SessionState.IN_REVIEW.value},
            after_state={
                "state": SessionState.FINALIZED.value,
                "receipt_hash": receipt_hash,
                "request_hash": request_hash,
                "decisions_digest": decisions_digest,
            },
            correlation_id=correlation_id,
        )
        db.add(audit)

        db.flush()

        # Publish real-time events for session and department channels
        dept_id = None
        if hasattr(session, "offering") and session.offering and session.offering.subject:
            dept_id = session.offering.subject.department_id

        event_payload = {
            "session_id": session_id,
            "receipt_hash": receipt_hash,
            "total_present": total_present,
            "total_absent": total_absent,
            "committed_by": user_id,
            "committed_at": session.finalized_at.isoformat(),
        }

        broadcaster.publish_sync(
            EventMessage(
                event_type=RealtimeEventType.RECEIPT_ISSUED,
                channel=f"session:{session_id}",
                payload=event_payload,
            ),
            db=db,
        )
        if dept_id:
            broadcaster.publish_sync(
                EventMessage(
                    event_type=RealtimeEventType.DASHBOARD_STATS_UPDATED,
                    channel=f"department:{dept_id}",
                    payload=event_payload,
                ),
                db=db,
            )

        return receipt

    @staticmethod
    def _get_latest_receipt(db: Session, session_id: str) -> CommitReceipt | None:
        receipt_stmt = (
            select(CommitReceipt)
            .where(CommitReceipt.session_id == session_id)
            .order_by(CommitReceipt.receipt_version.desc(), CommitReceipt.committed_at.desc())
            .limit(1)
        )
        return db.execute(receipt_stmt).scalar_one_or_none()

    @staticmethod
    def _authorize_receipt_access(db: Session, session_id: str, user: User, denial_message: str) -> CommitReceipt:
        receipt = CommitService._get_latest_receipt(db, session_id)
        if not receipt:
            raise ResourceNotFoundError(resource="CommitReceipt", identifier=session_id)

        if user.role != UserRole.ADMIN:
            session = db.get(AttendanceSession, session_id)
            if not session:
                raise ResourceNotFoundError(resource="AttendanceSession", identifier=session_id)
            faculty = db.execute(select(Faculty).where(Faculty.user_id == user.id)).scalar_one_or_none()
            if not faculty or session.faculty_id != faculty.id:
                raise PermissionDeniedError(message=denial_message, reason_code="FACULTY_MISMATCH")
        return receipt

    @staticmethod
    def get_session_receipt(
        db: Session,
        session_id: str,
        user: User,
    ) -> CommitReceipt:
        """
        Retrieves the latest durable commit receipt for a finalized session.
        Enforces that only the conducting faculty owner or an administrator can access it.
        """
        return CommitService._authorize_receipt_access(
            db,
            session_id,
            user,
            "Only the conducting faculty member or an administrator may access this commit receipt.",
        )

    @staticmethod
    def apply_attendance_correction(
        db: Session,
        session_id: str,
        user: User,
        request: AttendanceCorrectionRequest,
        correlation_id: str,
    ) -> AttendanceCorrectionResponse:
        """
        Applies an audited post-commit attendance correction or processes an official student appeal.
        Enforces:
        1. Caller authorization: conducting faculty or administrator only (IDOR safe).
        2. Session state must be FINALIZED.
        3. Unit must be a conducted unit within this session.
        4. AttendanceRecord must exist for (session_id, unit_id, student_id).
        5. Emits an immutable AuditEvent (POST_COMMIT_OVERRIDE or APPEAL_PROCESSED) with before/after state.
        6. Reconciles CommitReceipt aggregate metrics.
        """
        session_stmt = (
            select(AttendanceSession)
            .options(selectinload(AttendanceSession.units))
            .where(AttendanceSession.id == session_id)
            .with_for_update()
        )
        session = db.execute(session_stmt).scalar_one_or_none()
        if not session:
            raise ResourceNotFoundError(resource="AttendanceSession", identifier=session_id)

        from app.services.academic_service import AcademicService

        # 1. Authorization Guard
        if user.role not in (UserRole.ADMIN, UserRole.SUPER_ADMIN, UserRole.DEVELOPER):
            faculty = db.execute(
                select(Faculty).where(Faculty.user_id == user.id)
            ).scalar_one_or_none()
            if not faculty or session.faculty_id != faculty.id:
                raise PermissionDeniedError(
                    message="Only the conducting faculty member or an administrator may apply attendance corrections.",
                    reason_code="FACULTY_MISMATCH",
                )
            AcademicService.verify_faculty_assignment(
                db=db,
                faculty_id=faculty.id,
                offering_id=session.offering_id,
                class_group_id=session.class_group_id,
                check_date=session.session_date,
                slot_id=session.slot_id,
            )

        AcademicService.require_open_term(db, session.offering_id)

        # 2. State Guard
        curr_state_val = session.state.value if hasattr(session.state, "value") else str(session.state)
        fin_val = SessionState.FINALIZED.value if hasattr(SessionState.FINALIZED, "value") else str(SessionState.FINALIZED)
        if curr_state_val != fin_val:
            raise StateTransitionError(
                message=f"Attendance corrections can only be applied to FINALIZED sessions (current state: {curr_state_val}).",
                current_state=curr_state_val,
                attempted_state="FINALIZED",
                reason_code="SESSION_NOT_FINALIZED",
            )

        # 3. Unit validation
        unit = next((u for u in session.units if u.unit_index == request.unit_index and u.is_conducted), None)
        if not unit:
            raise ValueError(f"Unit index {request.unit_index} was not conducted in session {session_id}")

        # 4. Find record
        record_stmt = select(AttendanceRecord).where(
            and_(
                AttendanceRecord.session_id == session_id,
                AttendanceRecord.unit_id == unit.id,
                AttendanceRecord.student_id == request.student_id,
            )
        )
        record = db.execute(record_stmt).scalar_one_or_none()
        if not record:
            raise ResourceNotFoundError(
                resource="AttendanceRecord",
                identifier=f"student={request.student_id}, unit={request.unit_index}",
            )

        previous_status = record.status
        if previous_status == request.new_status:
            raise ValueError(
                f"Student attendance is already marked as {request.new_status.value} for unit {request.unit_index}."
            )

        action_type = request.action_type.upper().strip()
        if action_type not in ["OVERRIDE", "APPEAL"]:
            raise ValueError("action_type must be either 'OVERRIDE' or 'APPEAL'")

        action = AuditAction.POST_COMMIT_OVERRIDE if action_type == "OVERRIDE" else AuditAction.APPEAL_PROCESSED

        # 5. Mutate record with audit lineage
        previous_reason_code = record.reason_code
        record.status = request.new_status
        record.finalized_by_user_id = user.id
        record.reason_code = f"AUDIT_{action_type}"

        # 6. Append immutable AuditEvent
        now = utc_now()
        prev_val = previous_status.value if hasattr(previous_status, "value") else str(previous_status)
        new_val = request.new_status.value if hasattr(request.new_status, "value") else str(request.new_status)
        action_val = action.value if hasattr(action, "value") else str(action)

        audit_event = AuditEvent(
            session_id=session_id,
            actor_id=user.id,
            action=action,
            reason=f"[{action_type}] {request.reason}"[:255],
            before_state={"status": prev_val, "reason_code": previous_reason_code},
            after_state={
                "status": new_val,
                "reason_code": record.reason_code,
                "reason": request.reason,
                "reference_document": request.reference_document,
                "student_id": record.student_id,
                "unit_id": record.unit_id,
            },
            correlation_id=correlation_id,
            timestamp=now,
        )
        db.flush()

        receipt_id = CommitService.issue_correction_receipt(db, session_id, user.id, now)
        if receipt_id:
            audit_event.after_state = {
                **audit_event.after_state,
                "receipt_id": receipt_id,
                "decisions_digest": CommitService.compute_session_decisions_digest(db, session_id),
            }

        db.add(audit_event)
        db.flush()

        broadcaster.publish_sync(
            EventMessage(
                event_type=RealtimeEventType.SESSION_STATE_CHANGED,
                channel=f"session:{session_id}",
                payload={
                    "session_id": session_id,
                    "action": action_type,
                    "student_id": request.student_id,
                    "unit_index": request.unit_index,
                    "new_status": new_val,
                },
            ),
            db=db,
        )

        return AttendanceCorrectionResponse(
            record_id=record.id,
            session_id=session_id,
            student_id=request.student_id,
            unit_index=request.unit_index,
            previous_status=previous_status,
            new_status=request.new_status,
            action=action_val,
            audit_event_id=audit_event.id,
            updated_at=now,
        )

    @staticmethod
    def issue_correction_receipt(db: Session, session_id: str, actor_id: str, now: datetime) -> str | None:
        """Issue a signed successor after locking the session and updating its ledger."""
        db.flush()
        latest_receipt = CommitService._get_latest_receipt(db, session_id)
        if latest_receipt is None:
            return None
        ledger_rows = db.execute(
            select(AttendanceRecord.unit_id, AttendanceRecord.student_id, AttendanceRecord.status)
            .where(AttendanceRecord.session_id == session_id)
        ).all()
        new_present = sum(1 for _, _, st in ledger_rows if st == AttendanceStatus.PRESENT_CONFIRMED)
        new_absent = sum(1 for _, _, st in ledger_rows if st == AttendanceStatus.ABSENT_CONFIRMED)
        decisions_digest = CommitService.compute_decisions_digest(ledger_rows)
        next_version = (latest_receipt.receipt_version or 1) + 1
        correction_key = f"correction-{uuid.uuid4()}"
        correction_payload = CommitService.compute_receipt_payload(
            session_id=session_id,
            idempotency_key=correction_key,
            user_id=actor_id,
            total_conducted=latest_receipt.total_conducted_units,
            total_present=new_present,
            total_absent=new_absent,
            committed_at=now,
            receipt_version=next_version,
            parent_receipt_id=latest_receipt.id,
        )
        correction_receipt = CommitReceipt(
            session_id=session_id,
            idempotency_key=correction_key,
            committed_by_user_id=actor_id,
            total_conducted_units=latest_receipt.total_conducted_units,
            total_present_records=new_present,
            total_absent_records=new_absent,
            receipt_hash=CommitService.compute_receipt_signature(correction_payload),
            receipt_version=next_version,
            parent_receipt_id=latest_receipt.id,
            model_version=latest_receipt.model_version,
            calibration_threshold=latest_receipt.calibration_threshold,
            committed_at=now,
        )
        db.add(correction_receipt)
        db.flush()
        return correction_receipt.id

    @staticmethod
    def verify_session_receipt(
        db: Session,
        session_id: str,
        user: User,
    ) -> ReceiptVerificationResponse:
        """
        Cryptographically verifies the authenticity and ledger consistency of a commit receipt.
        Recomputes HMAC signature and cross-checks actual database attendance records.
        """
        receipt = CommitService._authorize_receipt_access(
            db,
            session_id,
            user,
            "Only the conducting faculty member or an administrator may verify this receipt.",
        )

        ledger = db.execute(select(
            AttendanceRecord.unit_id, AttendanceRecord.student_id, AttendanceRecord.status,
        ).where(AttendanceRecord.session_id == session_id)).all()

        decisions_digest = CommitService.compute_decisions_digest(ledger)

        # 1. Recompute expected keyed HMAC-SHA256 signature on CommitReceipt metadata & totals
        payload = CommitService.compute_receipt_payload(
            session_id=session_id,
            idempotency_key=receipt.idempotency_key,
            user_id=receipt.committed_by_user_id,
            total_conducted=receipt.total_conducted_units,
            total_present=receipt.total_present_records,
            total_absent=receipt.total_absent_records,
            committed_at=receipt.committed_at,
            receipt_version=receipt.receipt_version or 1,
            parent_receipt_id=receipt.parent_receipt_id,
        )
        expected_hmac = CommitService.compute_receipt_signature(payload)
        signature_verified = hmac.compare_digest(receipt.receipt_hash or "", expected_hmac)
        if not signature_verified and not settings.RECEIPT_SIGNING_KEY.get_secret_value().strip():
            # Legacy compatibility strictly for historical receipts signed with raw SECRET_KEY before v2 domain separation.
            legacy_hmac = CommitService.compute_receipt_signature(
                payload, key=settings.SECRET_KEY.encode("utf-8"),
            )
            signature_verified = hmac.compare_digest(receipt.receipt_hash or "", legacy_hmac)

        # A complete ledger has exactly one allowed status for each roster
        # member in each conducted unit, including excused decisions.
        students = set(db.scalars(
            select(SnapshotStudentItem.student_id)
            .join(RosterSnapshot, SnapshotStudentItem.snapshot_id == RosterSnapshot.id)
            .where(RosterSnapshot.session_id == session_id)
        ))
        units = set(db.scalars(
            select(AttendanceUnit.id).where(
                AttendanceUnit.session_id == session_id, AttendanceUnit.is_conducted.is_(True),
            )
        ))
        expected_digest = None
        audit_rows = db.execute(
            select(AuditEvent)
            .where(AuditEvent.session_id == session_id)
            .order_by(AuditEvent.timestamp.asc())
        ).scalars().all()
        matching_digests = [
            (ev.after_state or {})["decisions_digest"]
            for ev in audit_rows
            if "decisions_digest" in (ev.after_state or {})
            and (
                (ev.after_state or {}).get("receipt_id") == receipt.id
                or (ev.after_state or {}).get("receipt_hash") == receipt.receipt_hash
            )
        ]
        if matching_digests:
            # First immutable audit entry wins; any conflicting duplicate entry invalidates verification.
            expected_digest = matching_digests[0]
            if any(not hmac.compare_digest(d, expected_digest) for d in matching_digests[1:]):
                expected_digest = "__CONFLICTING_AUDIT_DIGESTS__"
        elif audit_rows:
            digests = [
                (ev.after_state or {})["decisions_digest"]
                for ev in audit_rows
                if "decisions_digest" in (ev.after_state or {})
            ]
            if digests:
                expected_digest = digests[-1]

        allowed_statuses = set(AttendanceStatus)
        ledger_matched = (
            bool(students and units)
            and len(units) == receipt.total_conducted_units
            and len(ledger) == len(students) * len(units)
            and all(unit in units and student in students and status in allowed_statuses
                    for unit, student, status in ledger)
            and sum(status == AttendanceStatus.PRESENT_CONFIRMED for _, _, status in ledger)
                == receipt.total_present_records
            and sum(status == AttendanceStatus.ABSENT_CONFIRMED for _, _, status in ledger)
                == receipt.total_absent_records
            and (expected_digest is None or hmac.compare_digest(decisions_digest, expected_digest))
        )

        return ReceiptVerificationResponse(
            session_id=session_id,
            receipt_id=receipt.id,
            is_valid=signature_verified and ledger_matched,
            signature_verified=signature_verified,
            ledger_records_matched=ledger_matched,
            total_conducted_units=receipt.total_conducted_units,
            total_present_records=receipt.total_present_records,
            total_absent_records=receipt.total_absent_records,
            receipt_hash=receipt.receipt_hash,
            verified_at=utc_now(),
        )
