"""
K² FRS — Session Lifecycle & Conducted Unit Management Service.
"""

from datetime import date
from typing import List, Optional
from sqlalchemy import select, and_, or_
from sqlalchemy.orm import selectinload, Session
from app.core.errors import ResourceNotFoundError, StateTransitionError
from app.domain.enums import SessionState, UnitStatus
from app.domain.models.session import AttendanceSession, AttendanceUnit, RosterSnapshot
from app.schemas.session import SessionCreateRequest
from app.schemas.events import EventMessage, RealtimeEventType
from app.services.event_broadcaster import broadcaster
from app.services.academic_service import AcademicService
from app.services.roster_service import RosterService


class SessionService:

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
        session_date = data.session_date or date.today()

        # 1. Server-side faculty assignment check & cancellation guard
        AcademicService.verify_faculty_assignment(
            db=db,
            faculty_id=faculty_id,
            offering_id=data.offering_id,
            class_group_id=data.class_group_id,
            check_date=session_date,
        )
        AcademicService.require_open_term(db, data.offering_id)
        from app.domain.models.academic import TimetableException
        exception = db.scalar(
            select(TimetableException).where(
                TimetableException.offering_id == data.offering_id,
                TimetableException.exception_date == session_date,
                or_(
                    TimetableException.exception_type == "CANCELLED",
                    and_(
                        TimetableException.exception_type == "RESCHEDULED",
                        TimetableException.slot_id.is_(None),
                        TimetableException.rescheduled_date != session_date,
                    ),
                ),
            ).order_by(TimetableException.exception_type, TimetableException.id).limit(1)
        )
        if exception:
            raise StateTransitionError(
                message=f"The class on {session_date.isoformat()} was {exception.exception_type.lower()}.",
                current_state=exception.exception_type,
                attempted_state="ROSTER_FROZEN",
                reason_code=f"CLASS_{exception.exception_type}_ON_DATE",
            )

        # 2. Create session entity
        session = AttendanceSession(
            offering_id=data.offering_id,
            class_group_id=data.class_group_id,
            faculty_id=faculty_id,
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
            class_group_id=data.class_group_id,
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
