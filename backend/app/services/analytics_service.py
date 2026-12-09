"""
K² FRS — Attendance Denominator Arithmetic & Reporting Service.
Enforces that attendance percentage is calculated per student per conducted instructional unit.
Zero denominator yields None (N/A) rather than misleading 0% or 100%.
"""

from collections import defaultdict
from typing import Dict, List, Optional, Tuple
from sqlalchemy import select, func, and_, or_
from sqlalchemy.orm import Session
from app.domain.enums import AttendanceStatus, SessionState, UnitStatus, EnrollmentStatus
from app.domain.models.academic import SubjectOffering
from app.domain.models.session import AttendanceSession, AttendanceUnit, RosterSnapshot, SnapshotStudentItem
from app.domain.models.student import Student, Enrollment
from app.domain.models.attendance import AttendanceRecord
from app.schemas.attendance import (
    StudentAttendanceStat,
    OfferingAttendanceAnalyticsResponse,
)

ATTENDED_STATUSES = (AttendanceStatus.PRESENT_CONFIRMED, AttendanceStatus.EXCUSED)


def compute_attendance_percent(attended: int, eligible: int) -> Optional[float]:
    """K² FRS denominator invariant: zero eligible units yields None (N/A)."""
    if eligible <= 0:
        return None
    return round((attended / eligible) * 100.0, 2)


def classify_attendance_status(percent: Optional[float]) -> str:
    """Authoritative threshold classification shared across student, faculty, CSV, and Excel."""
    if percent is None:
        return "NOT_EVALUATED"
    if percent >= 75.0:
        return "ELIGIBLE"
    if percent >= 65.0:
        return "CONDONATION_REQUIRED"
    return "DETENTION_RISK"


class AnalyticsService:

    @staticmethod
    def resolve_offering_id(db: Session, offering_id: str) -> str:
        offering = db.get(SubjectOffering, offering_id)
        if offering:
            return offering_id
        from app.domain.models.academic import Subject
        code_candidate = offering_id.replace("OFF-", "").split("-")[0]
        matched = (
            db.execute(
                select(SubjectOffering.id)
                .join(Subject, Subject.id == SubjectOffering.subject_id)
                .where(Subject.code.ilike(f"%{code_candidate}%"))
            ).scalars().first()
        )
        return matched or offering_id

    @staticmethod
    def compute_offering_student_metrics(
        db: Session,
        offering_id: str,
        student_ids: Optional[List[str]] = None,
    ) -> Tuple[int, int, Dict[str, Tuple[int, int]]]:
        """
        Single authoritative set-based attendance calculator across portals and exports.
        Returns (total_sessions, total_conducted_units, {student_id: (attended, eligible)}).
        """
        resolved_offering_id = AnalyticsService.resolve_offering_id(db, offering_id)
        finalized_session_ids = list(
            db.execute(
                select(AttendanceSession.id).where(
                    and_(
                        AttendanceSession.offering_id == resolved_offering_id,
                        AttendanceSession.state != SessionState.CANCELLED,
                        or_(
                            AttendanceSession.state == SessionState.FINALIZED,
                            AttendanceSession.finalized_at.isnot(None),
                        ),
                    )
                )
            ).scalars().all()
        )
        total_sessions = len(finalized_session_ids)
        if not finalized_session_ids:
            return 0, 0, {sid: (0, 0) for sid in (student_ids or [])}

        unit_rows = db.execute(
            select(AttendanceUnit.id, AttendanceUnit.session_id).where(
                and_(
                    AttendanceUnit.session_id.in_(finalized_session_ids),
                    AttendanceUnit.is_conducted.is_(True),
                    AttendanceUnit.status != UnitStatus.NOT_CONDUCTED,
                )
            )
        ).all()
        unit_to_session = {uid: sid for uid, sid in unit_rows}
        session_conducted_counts: Dict[str, int] = defaultdict(int)
        for _, sess_id in unit_rows:
            session_conducted_counts[sess_id] += 1
        total_conducted = len(unit_rows)

        snap_rows = db.execute(
            select(RosterSnapshot.id, RosterSnapshot.session_id).where(
                RosterSnapshot.session_id.in_(finalized_session_ids)
            )
        ).all()
        snapshot_sessions = {sess_id for _, sess_id in snap_rows}
        snapshotless_conducted = sum(
            session_conducted_counts[sess_id]
            for sess_id in finalized_session_ids
            if sess_id not in snapshot_sessions
        )

        eligible_by_student: Dict[str, int] = defaultdict(int)
        eligible_pairs: set[Tuple[str, str]] = set()
        if snap_rows:
            snap_to_session = {snap_id: sess_id for snap_id, sess_id in snap_rows}
            snap_item_stmt = select(SnapshotStudentItem.student_id, SnapshotStudentItem.snapshot_id).where(
                SnapshotStudentItem.snapshot_id.in_(snap_to_session.keys())
            )
            if student_ids is not None:
                if not student_ids:
                    return total_sessions, total_conducted, {}
                snap_item_stmt = snap_item_stmt.where(SnapshotStudentItem.student_id.in_(student_ids))
            for st_id, snap_id in db.execute(snap_item_stmt).all():
                sess_id = snap_to_session[snap_id]
                eligible_pairs.add((st_id, sess_id))
                eligible_by_student[st_id] += session_conducted_counts.get(sess_id, 0)

        attended_by_student: Dict[str, int] = defaultdict(int)
        if unit_to_session:
            att_stmt = select(
                AttendanceRecord.student_id,
                AttendanceRecord.unit_id,
                AttendanceRecord.session_id,
            ).where(
                and_(
                    AttendanceRecord.session_id.in_(finalized_session_ids),
                    AttendanceRecord.unit_id.in_(unit_to_session.keys()),
                    AttendanceRecord.status.in_(ATTENDED_STATUSES),
                )
            )
            if student_ids is not None:
                att_stmt = att_stmt.where(AttendanceRecord.student_id.in_(student_ids))
            for st_id, uid, sess_id in db.execute(att_stmt).all():
                if unit_to_session.get(uid) != sess_id:
                    continue
                if sess_id not in snapshot_sessions or (st_id, sess_id) in eligible_pairs:
                    attended_by_student[st_id] += 1

        target_ids = student_ids if student_ids is not None else list(set(eligible_by_student) | set(attended_by_student))
        metrics: Dict[str, Tuple[int, int]] = {}
        for st_id in target_ids:
            eligible = eligible_by_student.get(st_id, 0) + snapshotless_conducted
            attended = attended_by_student.get(st_id, 0)
            metrics[st_id] = (attended, eligible)
        return total_sessions, total_conducted, metrics

    @staticmethod
    def get_offering_attendance_analytics(
        db: Session,
        offering_id: str,
    ) -> OfferingAttendanceAnalyticsResponse:
        """
        Calculates authoritative institutional attendance stats from committed records.
        Enforces per-student eligibility: denominator is derived from student's inclusion
        in the frozen session roster snapshots and conducted units.
        """
        resolved_offering_id = AnalyticsService.resolve_offering_id(db, offering_id)
        students_stmt = (
            select(Student)
            .join(Enrollment, Enrollment.student_id == Student.id)
            .where(
                and_(
                    Enrollment.offering_id == resolved_offering_id,
                    Enrollment.status == EnrollmentStatus.ACTIVE,
                )
            )
            .order_by(Student.roll_number)
        )
        students = list(db.execute(students_stmt).scalars().all())
        student_ids = [s.id for s in students]
        total_sessions, total_conducted, metrics = AnalyticsService.compute_offering_student_metrics(
            db, resolved_offering_id, student_ids=student_ids,
        )

        student_stats: List[StudentAttendanceStat] = []
        for student in students:
            attended_count, student_eligible_units = metrics.get(student.id, (0, 0))
            pct = compute_attendance_percent(attended_count, student_eligible_units)
            student_stats.append(
                StudentAttendanceStat(
                    student_id=student.id,
                    roll_number=student.roll_number,
                    full_name=student.full_name,
                    attended_conducted_units=attended_count,
                    eligible_conducted_units=student_eligible_units,
                    attendance_percent=pct,
                )
            )

        return OfferingAttendanceAnalyticsResponse(
            offering_id=resolved_offering_id,
            total_sessions=total_sessions,
            total_conducted_units=total_conducted,
            student_stats=student_stats,
        )
