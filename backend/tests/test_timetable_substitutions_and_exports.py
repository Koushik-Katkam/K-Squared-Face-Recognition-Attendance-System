"""
K² FRS — Timetable, Faculty Substitutions, Exceptions, Assignment Window & Export Parity Tests.
"""

from datetime import date, timedelta
from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session

from app.core.errors import PermissionDeniedError, StateTransitionError
from app.core.security import create_access_token, hash_password
from app.core.database import get_db
from app.domain.enums import AttendanceStatus, SessionState, UnitStatus, UserRole
from app.domain.models.academic import Faculty, FacultyAssignment, User
from app.domain.models.session import AttendanceSession, AttendanceUnit, RosterSnapshot, SnapshotStudentItem
from app.main import create_application
from app.schemas.academic import (
    FacultySubstitutionCreate,
    TimetableExceptionCreate,
    TimetableSlotCreate,
)
from app.schemas.attendance import AttendanceCommitRequest, StudentUnitDecision
from app.schemas.session import SessionCreateRequest
from app.services.academic_service import AcademicService
from app.services.commit_service import CommitService
from app.services.session_service import SessionService


def test_timetable_substitutions_and_cancelled_session_enforcement(db_session: Session, seed_data):
    admin_user = seed_data["admin_user"]
    faculty = seed_data["faculty"]
    offering = seed_data["offering"]
    dept = seed_data["department"]
    today = date.today()

    # Create a substitute faculty in same department
    sub_user = User(
        email="sub.faculty@kucet.ac.in",
        hashed_password=hash_password("pass123"),
        role=UserRole.FACULTY,
        department_id=dept.id,
    )
    db_session.add(sub_user)
    db_session.flush()
    sub_fac = Faculty(
        user_id=sub_user.id,
        employee_id="FAC-CSE-002",
        full_name="Dr. Ananya Rao",
        department_id=dept.id,
    )
    db_session.add(sub_fac)
    db_session.commit()

    # 1. Create timetable slot for original faculty today
    slot = AcademicService.create_timetable_slot(
        db=db_session,
        data=TimetableSlotCreate(
            offering_id=offering.id,
            faculty_id=faculty.id,
            day_of_week=today.weekday(),
            start_time="10:00",
            end_time="10:50",
            room_code="LH-202",
        ),
        user=admin_user,
    )
    assert slot.room_code == "LH-202"

    # 2. Create substitution for tomorrow & verify substitute faculty gains session creation authority on that date
    tomorrow = today + timedelta(days=1)
    sub = AcademicService.create_faculty_substitution(
        db=db_session,
        data=FacultySubstitutionCreate(
            offering_id=offering.id,
            slot_id=slot.id,
            original_faculty_id=faculty.id,
            substitute_faculty_id=sub_fac.id,
            substitution_date=tomorrow,
            reason="Faculty conference travel",
        ),
        user=admin_user,
    )
    assert sub.status == "APPROVED"

    sub_sched = AcademicService.get_faculty_schedule(db=db_session, faculty_id=sub_fac.id, start_date=today, days=3)
    assert any(e.schedule_status == "SUBSTITUTE_DUTY" and e.scheduled_date == tomorrow for e in sub_sched)

    orig_sched = AcademicService.get_faculty_schedule(db=db_session, faculty_id=faculty.id, start_date=today, days=3)
    assert any(e.schedule_status == "SCHEDULED" and e.scheduled_date == today for e in orig_sched)

    # Substitute CAN create a session on tomorrow, but NOT today
    with pytest.raises(PermissionDeniedError):
        SessionService.create_session(
            db_session,
            sub_fac.id,
            SessionCreateRequest(offering_id=offering.id, planned_units=1, session_date=today),
        )
    sub_session = SessionService.create_session(
        db_session,
        sub_fac.id,
        SessionCreateRequest(offering_id=offering.id, planned_units=1, session_date=tomorrow),
    )
    assert sub_session.faculty_id == sub_fac.id

    # 3. Cancelled class exception blocks session creation on cancelled date
    AcademicService.create_timetable_exception(
        db=db_session,
        data=TimetableExceptionCreate(
            offering_id=offering.id,
            slot_id=slot.id,
            exception_date=today,
            exception_type="CANCELLED",
            reason="University foundation day",
        ),
        user=admin_user,
    )
    with pytest.raises(StateTransitionError) as exc_cancel:
        SessionService.create_session(
            db_session,
            faculty.id,
            SessionCreateRequest(offering_id=offering.id, planned_units=1, session_date=today),
        )
    assert exc_cancel.value.reason_code == "CLASS_CANCELLED_ON_DATE"


def test_assignment_date_window_enforced_on_commit_and_review(db_session: Session, seed_data):
    faculty = seed_data["faculty"]
    fac_user = seed_data["faculty_user"]
    students = seed_data["students"]
    offering = seed_data["offering"]

    # Expire faculty assignment in the past
    asg = db_session.query(FacultyAssignment).filter_by(offering_id=offering.id, faculty_id=faculty.id).first()
    asg.end_date = date.today() - timedelta(days=5)
    db_session.commit()

    session = AttendanceSession(
        offering_id=offering.id,
        faculty_id=faculty.id,
        session_date=date.today(),
        state=SessionState.IN_REVIEW,
        planned_units=1,
    )
    db_session.add(session)
    db_session.flush()
    db_session.add(AttendanceUnit(session_id=session.id, unit_index=1, is_conducted=True, status=UnitStatus.PENDING))
    snap = RosterSnapshot(session_id=session.id, snapshot_version=1, total_eligible_students=len(students))
    db_session.add(snap)
    db_session.flush()
    for s in students:
        db_session.add(
            SnapshotStudentItem(
                snapshot_id=snap.id,
                student_id=s.id,
                roll_number=s.roll_number,
                full_name=s.full_name,
                cohort_id=s.cohort_id,
            )
        )
    db_session.commit()

    with pytest.raises(PermissionDeniedError) as exc_commit:
        CommitService.commit_session_attendance(
            db=db_session,
            session_id=session.id,
            user_id=fac_user.id,
            faculty_id=faculty.id,
            request=AttendanceCommitRequest(
                idempotency_key="expired-asg-commit-01",
                conducted_unit_indices=[1],
                decisions=[
                    StudentUnitDecision(student_id=s.id, unit_index=1, status=AttendanceStatus.PRESENT_CONFIRMED)
                    for s in students
                ],
            ),
            correlation_id="corr-expired-asg",
        )
    assert exc_commit.value.reason_code == "FACULTY_NOT_ASSIGNED"


def test_student_export_consent_corrections_export_and_health_disk(db_session: Session, seed_data):
    app = create_application()
    app.dependency_overrides[get_db] = lambda: db_session
    client = TestClient(app)

    admin_user = seed_data["admin_user"]
    offering = seed_data["offering"]
    student = seed_data["students"][0]
    student.institutional_email = "23cse01@kucet.ac.in"
    s_user = User(
        email="23cse01@kucet.ac.in",
        hashed_password=hash_password("pass123"),
        role=UserRole.STUDENT,
        department_id=seed_data["department"].id,
        student_id=student.id,
    )
    db_session.add(s_user)
    db_session.commit()

    s_headers = {"Authorization": f"Bearer {create_access_token(subject=s_user.id, role='STUDENT')}"}
    a_headers = {"Authorization": f"Bearer {create_access_token(subject=admin_user.id, role='ADMIN')}"}

    res_csv = client.get("/api/v1/student/me/attendance/export", headers=s_headers)
    assert res_csv.status_code == 200
    assert len(res_csv.headers.get("x-export-sha256", "")) == 64
    assert "Roll Number,Student Name" in res_csv.text

    res_consent = client.get("/api/v1/student/me/consent", headers=s_headers)
    assert res_consent.status_code == 200
    assert res_consent.json()["data"]["student_id"] == student.id

    res_corr = client.get(f"/api/v1/offerings/{offering.id}/corrections/export/csv", headers=a_headers)
    assert res_corr.status_code == 200
    assert len(res_corr.headers.get("x-export-sha256", "")) == 64

    res_metrics = client.get("/api/v1/health/metrics")
    assert res_metrics.status_code == 200
    assert "frs_storage_free_megabytes" in res_metrics.text


def test_timetable_rejects_overlaps_and_allows_adjacent_slots(db_session, seed_data):
    from app.core.errors import BusinessRuleViolationError

    admin = seed_data["admin_user"]
    slot = TimetableSlotCreate(
        offering_id=seed_data["offering"].id, faculty_id=seed_data["faculty"].id,
        day_of_week=0, start_time="09:00", end_time="10:00",
    )
    AcademicService.create_timetable_slot(db_session, slot, admin)
    with pytest.raises(BusinessRuleViolationError, match="overlaps"):
        AcademicService.create_timetable_slot(
            db_session, slot.model_copy(update={"start_time": "09:30", "end_time": "10:30"}), admin,
        )
    AcademicService.create_timetable_slot(
        db_session, slot.model_copy(update={"start_time": "10:00", "end_time": "11:00"}), admin,
    )


def test_semester_closure_and_reopening_are_audited(db_session, seed_data):
    from sqlalchemy import select
    from app.core.errors import BusinessRuleViolationError
    from app.domain.enums import AuditAction
    from app.domain.models.audit import AuditEvent
    from app.schemas.academic import TermUpdate

    offering = seed_data["offering"]
    actor = seed_data["admin_user"]
    with pytest.raises(PermissionDeniedError):
        AcademicService.update_term(
            db_session, offering.term_id, TermUpdate(is_active=False), actor, "term-test",
        )
    actor.role = UserRole.SUPER_ADMIN
    with pytest.raises(BusinessRuleViolationError, match="reason is required"):
        AcademicService.update_term(
            db_session, offering.term_id, TermUpdate(is_active=False), actor, "term-test",
        )
    AcademicService.update_term(
        db_session, offering.term_id,
        TermUpdate(is_active=False, status_reason="Semester reconciliation complete"), actor, "term-test",
    )
    with pytest.raises(BusinessRuleViolationError, match="open semester"):
        AcademicService.require_open_term(db_session, offering.id)
    AcademicService.update_term(
        db_session, offering.term_id,
        TermUpdate(is_active=True, status_reason="Approved attendance correction"), actor, "term-test",
    )
    AcademicService.require_open_term(db_session, offering.id)
    events = db_session.scalars(select(AuditEvent).where(
        AuditEvent.action == AuditAction.TERM_STATUS_CHANGED,
    )).all()
    assert sorted(event.after_state["is_active"] for event in events) == [False, True]
    assert all(event.actor_id == actor.id for event in events)


def test_rescheduled_slot_appears_in_replacement_window(db_session, seed_data):
    from app.core.errors import BusinessRuleViolationError

    scheduled = date.today()
    replacement = scheduled + timedelta(days=8)
    faculty = seed_data["faculty"]
    admin = seed_data["admin_user"]
    offering = seed_data["offering"]
    slot = AcademicService.create_timetable_slot(db_session, TimetableSlotCreate(
        offering_id=offering.id, faculty_id=faculty.id, day_of_week=scheduled.weekday(),
        start_time="09:00", end_time="10:00",
    ), admin)
    exception = TimetableExceptionCreate(
        offering_id=offering.id, slot_id=slot.id, exception_date=scheduled,
        exception_type="RESCHEDULED", reason="Classroom maintenance",
    )
    with pytest.raises(BusinessRuleViolationError, match="replacement date"):
        AcademicService.create_timetable_exception(db_session, exception, admin)
    AcademicService.create_timetable_exception(db_session, exception.model_copy(update={
        "rescheduled_date": replacement, "rescheduled_start_time": "11:00",
        "rescheduled_end_time": "12:00", "rescheduled_room_code": " LH-202 ",
    }), admin)
    assert AcademicService.get_faculty_schedule(db_session, faculty.id, scheduled, days=1) == []
    entries = AcademicService.get_faculty_schedule(db_session, faculty.id, replacement, days=1)
    assert [(entry.schedule_status, entry.start_time, entry.room_code) for entry in entries] == [
        ("RESCHEDULED", "11:00", "LH-202"),
    ]


def test_scheduled_sessions_bind_occurrence_and_retry_key(db_session, seed_data):
    from app.core.errors import ConflictError, IdempotencyConflictError
    from app.schemas.academic import TimetableSlotCreate

    offering, faculty, admin = (seed_data[name] for name in ("offering", "faculty", "admin_user"))
    today = date.today()
    first = TimetableSlotCreate(offering_id=offering.id, faculty_id=faculty.id,
        day_of_week=today.weekday(), start_time="09:00", end_time="10:00")
    morning = AcademicService.create_timetable_slot(db_session, first, admin)
    afternoon = AcademicService.create_timetable_slot(db_session,
        first.model_copy(update={"start_time": "14:00", "end_time": "15:00"}), admin)
    AcademicService.create_timetable_exception(db_session, TimetableExceptionCreate(
        offering_id=offering.id, slot_id=morning.id, exception_date=today,
        exception_type="CANCELLED", reason="Morning class cancelled"), admin)
    request = SessionCreateRequest(offering_id=offering.id, session_date=today, slot_id=afternoon.id,
                                   client_request_id="registration-retry-001")
    created = SessionService.create_session(db_session, faculty.id, request)
    db_session.commit()
    assert created.slot_id == afternoon.id
    assert SessionService.create_session(db_session, faculty.id, request).id == created.id
    with pytest.raises(IdempotencyConflictError):
        SessionService.create_session(db_session, faculty.id, request.model_copy(update={"planned_units": 2}))
    with pytest.raises(ConflictError):
        SessionService.create_session(db_session, faculty.id, request.model_copy(update={"client_request_id": None}))
    with pytest.raises(StateTransitionError) as cancelled:
        SessionService.create_session(db_session, faculty.id,
            request.model_copy(update={"slot_id": morning.id, "client_request_id": None}))
    assert cancelled.value.reason_code == "CLASS_CANCELLED_ON_DATE"


def test_replacement_conflict_and_released_original_occurrence(db_session, seed_data):
    from app.core.errors import BusinessRuleViolationError
    offering, faculty, admin = (seed_data[name] for name in ("offering", "faculty", "admin_user"))
    today = date.today()
    tomorrow = today + timedelta(days=1)
    base = TimetableSlotCreate(offering_id=offering.id, faculty_id=faculty.id,
        day_of_week=today.weekday(), start_time="09:00", end_time="10:00")
    original = AcademicService.create_timetable_slot(db_session, base, admin)
    next_slot = AcademicService.create_timetable_slot(db_session, base.model_copy(update={"day_of_week": tomorrow.weekday()}), admin)
    replacement = TimetableExceptionCreate(offering_id=offering.id, slot_id=original.id, exception_date=today,
        exception_type="RESCHEDULED", reason="Maintenance closure", rescheduled_date=tomorrow,
        rescheduled_start_time="09:30", rescheduled_end_time="10:30", rescheduled_room_code="lh-101")
    with pytest.raises(BusinessRuleViolationError) as conflict:
        AcademicService.create_timetable_exception(db_session, replacement, admin)
    assert conflict.value.reason_code == "TIMETABLE_CONFLICT"
    AcademicService.create_timetable_exception(db_session, TimetableExceptionCreate(
        offering_id=offering.id, slot_id=next_slot.id, exception_date=tomorrow,
        exception_type="CANCELLED", reason="Cancelled replacement-day class"), admin)
    AcademicService.create_timetable_exception(db_session, replacement, admin)
    request = SessionCreateRequest(offering_id=offering.id, slot_id=original.id, session_date=today)
    with pytest.raises(StateTransitionError):
        SessionService.create_session(db_session, faculty.id, request)
    moved = SessionService.create_session(db_session, faculty.id, request.model_copy(update={"session_date": tomorrow}))
    assert moved.slot_id == original.id
