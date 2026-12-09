"""
K² FRS — Session Lifecycle & Conducted Unit Management Service.
"""

from datetime import date
import hashlib
import json
from typing import List, Optional
from sqlalchemy import select, and_, or_
from sqlalchemy.orm import selectinload, Session
from app.core.config import settings
from app.core.errors import BusinessRuleViolationError, ConflictError, IdempotencyConflictError, PermissionDeniedError, ResourceNotFoundError, StateTransitionError
from app.domain.enums import SessionState, UnitStatus
from app.domain.models.academic import FacultySubstitution, TimetableException, TimetableSlot
from app.domain.models.session import AttendanceSession, AttendanceUnit, RosterSnapshot
from app.schemas.session import SessionCreateRequest
from app.schemas.events import EventMessage, RealtimeEventType
from app.services.event_broadcaster import broadcaster
from app.services.academic_service import AcademicService
from app.services.roster_service import RosterService


class SessionService:

    @staticmethod
    def resolve_scheduled_slot(db: Session, faculty_id: str, offering_id: str, on_date: date, slot_id: Optional[str]):
        """Resolve a dated teaching duty; preserve ad-hoc sessions outside scheduled occurrences."""
        exceptions = list(db.scalars(select(TimetableException).where(
            TimetableException.offering_id == offering_id,
            (TimetableException.exception_date == on_date) | (TimetableException.rescheduled_date == on_date),
        )))
        substitutions = list(db.scalars(select(FacultySubstitution).where(
            FacultySubstitution.offering_id == offering_id,
            FacultySubstitution.status == "APPROVED",
            FacultySubstitution.substitution_date == on_date,
        )))
        slots = select(TimetableSlot).where(TimetableSlot.offering_id == offering_id, TimetableSlot.is_active.is_(True))
        if slot_id:
            slots = slots.where(TimetableSlot.id == slot_id)
        eligible = []
        blocked = None
        delegated = False
        for slot in db.scalars(slots):
            relevant_subs = [sub for sub in substitutions if sub.original_faculty_id == slot.faculty_id
                             and sub.slot_id in (None, slot.id)]
            own_duty = slot.faculty_id == faculty_id
            covering = any(sub.substitute_faculty_id == faculty_id for sub in relevant_subs)
            if not own_duty and not covering:
                continue
            applicable = [exc for exc in exceptions if exc.slot_id in (None, slot.id)
                          and exc.exception_date.weekday() == slot.day_of_week]
            replacement = any(exc.exception_type == "RESCHEDULED" and exc.rescheduled_date == on_date
                              for exc in applicable)
            if not (slot.day_of_week == on_date.weekday() or replacement or covering):
                continue
            exceptions_today = [exc for exc in applicable if exc.exception_date == on_date
                                and (exc.exception_type == "CANCELLED" or exc.rescheduled_date != on_date)]
            if exceptions_today and not replacement:
                blocked = exceptions_today[0]
                continue
            if own_duty and relevant_subs:
                delegated = True
                continue
            eligible.append(slot)
        if len(eligible) > 1:
            raise BusinessRuleViolationError("Select the timetable slot for this session.", "SCHEDULE_SLOT_REQUIRED")
        if eligible:
            return eligible[0]
        if not blocked:
            blocked = next((exc for exc in exceptions if exc.slot_id is None and exc.exception_date == on_date
                            and (exc.exception_type == "CANCELLED" or exc.rescheduled_date != on_date)), None)
        if blocked:
            raise StateTransitionError("This class occurrence is cancelled or moved to another date.",
                blocked.exception_type, "ROSTER_FROZEN", f"CLASS_{blocked.exception_type}_ON_DATE")
        if delegated or slot_id:
            raise PermissionDeniedError(message="There is no matching teaching duty for this slot on the selected date.",
                                        reason_code="SCHEDULE_DUTY_UNAVAILABLE")
        return None

    @staticmethod
    def create_session(
        db: Session,
        faculty_id: str,
        data: SessionCreateRequest,
    ) -> AttendanceSession:
        """
        Initializes an attendance session:
        1. Validates faculty authorization against effective assignment.
        2. Creates session and configured unit structures (1-4).
        3. Freezes immutable roster snapshot.
        """
        session_date = data.session_date or settings.campus_today()

        # Serialize occurrence selection per offering/date against timetable changes and duplicate starts.
        if db.get_bind().dialect.name == "postgresql":
            from sqlalchemy import text
            conflict_lock_key = int.from_bytes(
                hashlib.sha256(f"{data.offering_id}:{session_date.isoformat()}".encode("utf-8")).digest()[:4],
                "big",
                signed=True,
            )
            db.execute(text("SELECT pg_advisory_xact_lock(16308, :k)"), {"k": conflict_lock_key})
        digest = None
        if data.client_request_id:
            canonical = json.dumps(data.model_dump(mode="json", exclude={"client_request_id"}), sort_keys=True)
            digest = hashlib.sha256(canonical.encode()).hexdigest()
            existing = db.scalar(select(AttendanceSession).where(
                AttendanceSession.faculty_id == faculty_id,
                AttendanceSession.client_request_id == data.client_request_id,
            ))
            if existing:
                if existing.create_request_digest != digest:
                    raise IdempotencyConflictError(data.client_request_id)
                return SessionService.get_session_by_id(db, existing.id)

        slot = SessionService.resolve_scheduled_slot(db, faculty_id, data.offering_id, session_date, data.slot_id)
        group_id = data.class_group_id
        if slot:
            if group_id and group_id != slot.class_group_id:
                raise BusinessRuleViolationError("The selected group differs from the scheduled group.", "CLASS_GROUP_MISMATCH")
            group_id = slot.class_group_id
            if db.scalar(select(AttendanceSession.id).where(
                AttendanceSession.slot_id == slot.id, AttendanceSession.session_date == session_date,
            )):
                raise ConflictError("TimetableSlot", slot.id, "Attendance has already started for this occurrence.",
                                    "SCHEDULE_OCCURRENCE_STARTED")
        AcademicService.verify_faculty_assignment(
            db, faculty_id, data.offering_id, group_id, session_date, slot.id if slot else None,
        )
        AcademicService.require_open_term(db, data.offering_id)

        # 2. Create session entity
        session = AttendanceSession(
            offering_id=data.offering_id,
            class_group_id=group_id,
            faculty_id=faculty_id,
            slot_id=slot.id if slot else None,
            client_request_id=data.client_request_id,
            create_request_digest=digest,
            session_date=session_date,
            state=SessionState.DRAFT,
            planned_units=data.planned_units,
            model_version="yunet_2023mar_sface_2021dec",
            calibration_threshold=0.363,
        )
        db.add(session)
        db.flush()

        # 3. Create unit slots (1 to planned_units)
        for i in range(1, data.planned_units + 1):
            unit = AttendanceUnit(
                session_id=session.id,
                unit_index=i,
                is_conducted=True,
                status=UnitStatus.PENDING,
            )
            db.add(unit)
        db.flush()

        # 4. Freeze immutable roster snapshot
        RosterService.freeze_session_roster(
            db=db,
            session_id=session.id,
            offering_id=data.offering_id,
            class_group_id=group_id,
            effective_date=session_date,
        )

        session.state = SessionState.ROSTER_FROZEN
        db.flush()

        # Publish real-time session state event
        broadcaster.publish_sync(
            EventMessage(
                event_type=RealtimeEventType.SESSION_STATE_CHANGED,
                channel=f"session:{session.id}",
                payload={
                    "session_id": session.id,
                    "offering_id": session.offering_id,
                    "faculty_id": session.faculty_id,
                    "state": session.state.value,
                    "planned_units": session.planned_units,
                },
            ),
            db=db,
        )

        return SessionService.get_session_by_id(db, session.id)

    @staticmethod
    def get_session_by_id(db: Session, session_id: str) -> AttendanceSession:
        stmt = (
            select(AttendanceSession)
            .options(
                selectinload(AttendanceSession.units),
                selectinload(AttendanceSession.snapshot).selectinload(RosterSnapshot.items),
            )
            .where(AttendanceSession.id == session_id)
        )
        session = db.execute(stmt).scalar_one_or_none()
        if not session:
            raise ResourceNotFoundError("AttendanceSession", session_id)
        return session

    @staticmethod
    def confirm_conducted_unit(
        db: Session,
        session_id: str,
        unit_index: int,
        is_conducted: bool,
    ) -> AttendanceUnit:
        """Explicit faculty confirmation of which unit was actually conducted."""
        stmt = select(AttendanceUnit).where(
            and_(
                AttendanceUnit.session_id == session_id,
                AttendanceUnit.unit_index == unit_index,
            )
        )
        unit = db.execute(stmt).scalar_one_or_none()
        if not unit:
            raise ResourceNotFoundError("AttendanceUnit", f"session:{session_id}, unit:{unit_index}")

        unit.is_conducted = is_conducted
        unit.status = UnitStatus.CONDUCTED_CONFIRMED if is_conducted else UnitStatus.NOT_CONDUCTED
        db.flush()
        return unit
