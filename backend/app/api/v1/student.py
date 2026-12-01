"""
K² FRS — Student Portal API Endpoints.
Guarantees strict tenant isolation: students can only query their own attendance
and submit appeals against their own records.
"""

from datetime import datetime, timezone
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, ConfigDict, Field
from fastapi import APIRouter, Depends, status, HTTPException, Response
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user, get_correlation_id, require_roles
from app.core.database import get_db
from app.domain.enums import UserRole, AppealStatus
from app.domain.models.academic import User
from app.schemas.common import ResponseEnvelope
from app.schemas.attendance import AttendanceAppealCreate, AttendanceAppealResponse
from app.services.student_service import StudentService

router = APIRouter(prefix="/student", tags=["Student Portal & Attendance Dossier"])


class StudentProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    roll_number: str
    full_name: str
    institutional_email: Optional[str] = None
    cohort_name: str
    department_name: str
    department_code: str
    academic_year: str
    lifecycle_status: str = "ACTIVE"


class StudentAttendanceSummaryItem(BaseModel):
    offering_id: str
    subject_code: str
    subject_name: str
    section: str
    total_sessions: int
    eligible_conducted_units: int
    attended_conducted_units: int
    attendance_percent: Optional[float] = None
    eligibility_status: str


class AppealReviewRequest(BaseModel):
    approved: bool
    review_notes: str


class StudentDataCorrectionCreate(BaseModel):
    field_name: str = Field(..., min_length=2, max_length=50, examples=["full_name", "institutional_email"])
    requested_value: str = Field(..., min_length=1, max_length=255)
    reason: str = Field(..., min_length=5, max_length=500)


class StudentDataCorrectionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    student_id: str
    field_name: str
    requested_value: str
    current_value: Optional[str] = None
    reason: str
    status: str
    review_notes: Optional[str] = None
    reviewed_by_user_id: Optional[str] = None
    reviewed_at: Optional[datetime] = None
    created_at: datetime


class DataCorrectionReviewRequest(BaseModel):
    approved: bool
    review_notes: str = Field(..., min_length=3, max_length=500)


@router.get("/me", response_model=ResponseEnvelope[StudentProfileResponse])
def get_my_profile(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([UserRole.STUDENT])),
    correlation_id: str = Depends(get_correlation_id),
):
    """Retrieves authoritative student profile for currently logged in student."""
    student = StudentService.get_student_for_user(db, current_user)
    life_status = student.lifecycle_status.value if hasattr(student.lifecycle_status, "value") else str(student.lifecycle_status)
    data = StudentProfileResponse(
        id=student.id,
        roll_number=student.roll_number,
        full_name=student.full_name,
        institutional_email=student.institutional_email,
        cohort_name=student.cohort.name if student.cohort else "Assigned Cohort",
        department_name=student.cohort.department.name if student.cohort and student.cohort.department else "Department",
        department_code=student.cohort.department.code,
        academic_year=f"{student.cohort.admission_year}-{student.cohort.graduation_year}",
        lifecycle_status=life_status,
    )
    return ResponseEnvelope(data=data, correlation_id=correlation_id)


@router.get("/me/attendance", response_model=ResponseEnvelope[List[StudentAttendanceSummaryItem]])
def get_my_attendance_summary(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([UserRole.STUDENT])),
    correlation_id: str = Depends(get_correlation_id),
):
    """Calculates official attendance summary across all enrolled subjects for current student."""
    student = StudentService.get_student_for_user(db, current_user)
    summary = StudentService.get_attendance_summary(db, student)
    items = [StudentAttendanceSummaryItem(**s) for s in summary]
    return ResponseEnvelope(data=items, correlation_id=correlation_id)


@router.get("/me/attendance/export")
def export_my_attendance_csv(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([UserRole.STUDENT])),
):
    """Student-owned CSV attendance report export with CWE-1236 sanitization and SHA-256 manifest."""
    import csv
    import hashlib
    import io
    from app.api.v1.attendance import _sanitize_cell

    student = StudentService.get_student_for_user(db, current_user)
    summary = StudentService.get_attendance_summary(db, student)

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Roll Number", "Student Name", "Subject Code", "Subject Name", "Section", "Total Sessions", "Conducted Units", "Attended Units", "Attendance %", "Eligibility"])
    for item in summary:
        pct = f"{item['attendance_percent']:.2f}%" if item.get("attendance_percent") is not None else "N/A"
        writer.writerow([
            _sanitize_cell(student.roll_number),
            _sanitize_cell(student.full_name),
            _sanitize_cell(item["subject_code"]),
            _sanitize_cell(item["subject_name"]),
            _sanitize_cell(item["section"]),
            item["total_sessions"],
            item["eligible_conducted_units"],
            item["attended_conducted_units"],
            pct,
            _sanitize_cell(item["eligibility_status"]),
        ])

    csv_data = output.getvalue()
    digest = hashlib.sha256(csv_data.encode("utf-8")).hexdigest()
    return Response(
        content=csv_data,
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="student_{student.roll_number}_attendance.csv"',
            "X-Export-SHA256": digest,
            "X-Export-Generated-At": datetime.now(timezone.utc).isoformat(),
        },
    )


@router.get("/me/consent", response_model=ResponseEnvelope[Dict[str, Any]])
def get_my_consent_status(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([UserRole.STUDENT])),
    correlation_id: str = Depends(get_correlation_id),
):
    """Returns student biometric consent status and enrollment profile version."""
    from sqlalchemy import select
    from app.domain.models.student import EnrollmentProfile

    student = StudentService.get_student_for_user(db, current_user)
    profiles = list(
        db.execute(select(EnrollmentProfile).where(EnrollmentProfile.student_id == student.id)).scalars().all()
    )
    from app.domain.models.student import BiometricConsentRevision
    from app.services.consent_service import NOTICE_VERSION, PURPOSE
    history = db.scalars(select(BiometricConsentRevision).where(
        BiometricConsentRevision.student_id == student.id
    ).order_by(BiometricConsentRevision.revision.desc())).all()
    current = history[0] if history else None
    granted = bool(current and current.granted and current.notice_version == NOTICE_VERSION and current.purpose == PURPOSE)
    active = [p for p in profiles if p.is_active and p.vector_data]
    latest = profiles[0] if profiles else None
    return ResponseEnvelope(
        data={
            "student_id": student.id,
            "roll_number": student.roll_number,
            "biometric_consent_active": granted,
            "consent_revision": current.revision if current else 0,
            "history": [{"revision": r.revision, "granted": r.granted, "purpose": r.purpose,
                         "notice_version": r.notice_version, "recorded_at": r.recorded_at} for r in history],
            "profile_version": latest.profile_version if latest else None,
            "embedding_namespace": latest.embedding_namespace if latest else None,
            "alternative_roll_call_required": not granted or not active,
        },
        correlation_id=correlation_id,
    )


@router.get("/me/attendance/offerings/{offering_id}", response_model=ResponseEnvelope[Dict[str, Any]])
def get_my_offering_ledger(
    offering_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([UserRole.STUDENT])),
    correlation_id: str = Depends(get_correlation_id),
):
    """Granular unit-level attendance history for a single enrolled subject."""
    student = StudentService.get_student_for_user(db, current_user)
    ledger = StudentService.get_offering_ledger(db, student, offering_id)
    return ResponseEnvelope(data=ledger, correlation_id=correlation_id)


@router.post("/me/appeals", response_model=ResponseEnvelope[AttendanceAppealResponse], status_code=status.HTTP_201_CREATED)
def submit_my_appeal(
    data: AttendanceAppealCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([UserRole.STUDENT])),
    correlation_id: str = Depends(get_correlation_id),
):
    """Submits a formal student attendance appeal for an absent session unit."""
    student = StudentService.get_student_for_user(db, current_user)
    appeal = StudentService.submit_appeal(db, student, data, correlation_id)
    return ResponseEnvelope(data=AttendanceAppealResponse.model_validate(appeal), correlation_id=correlation_id)


@router.get("/me/appeals", response_model=ResponseEnvelope[List[AttendanceAppealResponse]])
def list_my_appeals(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([UserRole.STUDENT])),
    correlation_id: str = Depends(get_correlation_id),
):
    """Lists all appeals and review outcomes for the logged-in student."""
    student = StudentService.get_student_for_user(db, current_user)
    appeals = StudentService.list_student_appeals(db, student)
    items = [AttendanceAppealResponse.model_validate(a) for a in appeals]
    return ResponseEnvelope(data=items, correlation_id=correlation_id)


@router.get("/appeals/all", response_model=ResponseEnvelope[List[AttendanceAppealResponse]])
def list_all_appeals_admin(
    status_filter: Optional[AppealStatus] = None,
    limit: int = 100,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([UserRole.ADMIN, UserRole.SUPER_ADMIN, UserRole.FACULTY, UserRole.SUB_ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    """Administrative endpoint: lists student appeals, scoped by department for department admins."""
    appeals = StudentService.list_all_appeals(db, status=status_filter, limit=limit, user=current_user)
    items = [AttendanceAppealResponse.model_validate(a) for a in appeals]
    return ResponseEnvelope(data=items, correlation_id=correlation_id)


@router.post("/appeals/{appeal_id}/review", response_model=ResponseEnvelope[AttendanceAppealResponse])
def review_appeal_admin(
    appeal_id: str,
    req: AppealReviewRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([UserRole.ADMIN, UserRole.SUPER_ADMIN, UserRole.FACULTY, UserRole.SUB_ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    """Administrative endpoint: approves or rejects a student attendance appeal."""
    appeal = StudentService.review_appeal(
        db=db,
        appeal_id=appeal_id,
        reviewer=current_user,
        approved=req.approved,
        review_notes=req.review_notes,
        correlation_id=correlation_id,
    )
    return ResponseEnvelope(data=AttendanceAppealResponse.model_validate(appeal), correlation_id=correlation_id)


@router.post("/me/data-correction-request", response_model=ResponseEnvelope[StudentDataCorrectionResponse], status_code=status.HTTP_201_CREATED)
def submit_my_data_correction(
    data: StudentDataCorrectionCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([UserRole.STUDENT])),
    correlation_id: str = Depends(get_correlation_id),
):
    """Submits a formal student profile correction request."""
    student = StudentService.get_student_for_user(db, current_user)
    correction = StudentService.submit_data_correction(
        db=db,
        student=student,
        field_name=data.field_name,
        requested_value=data.requested_value,
        reason=data.reason,
        correlation_id=correlation_id,
    )
    return ResponseEnvelope(data=StudentDataCorrectionResponse.model_validate(correction), correlation_id=correlation_id)


@router.get("/me/data-correction-requests", response_model=ResponseEnvelope[List[StudentDataCorrectionResponse]])
def list_my_data_corrections(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([UserRole.STUDENT])),
    correlation_id: str = Depends(get_correlation_id),
):
    """Lists all profile correction requests submitted by the current student."""
    student = StudentService.get_student_for_user(db, current_user)
    corrections = StudentService.list_student_corrections(db, student)
    items = [StudentDataCorrectionResponse.model_validate(c) for c in corrections]
    return ResponseEnvelope(data=items, correlation_id=correlation_id)


@router.get("/data-corrections/all", response_model=ResponseEnvelope[List[StudentDataCorrectionResponse]])
def list_all_data_corrections_admin(
    status_filter: Optional[str] = None,
    limit: int = 100,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([UserRole.ADMIN, UserRole.SUPER_ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    """Administrative endpoint: lists student data correction requests, department-scoped for department admins."""
    corrections = StudentService.list_all_corrections(db, status=status_filter, limit=limit, user=current_user)
    items = [StudentDataCorrectionResponse.model_validate(c) for c in corrections]
    return ResponseEnvelope(data=items, correlation_id=correlation_id)


@router.post("/data-corrections/{request_id}/review", response_model=ResponseEnvelope[StudentDataCorrectionResponse])
def review_data_correction_admin(
    request_id: str,
    req: DataCorrectionReviewRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([UserRole.ADMIN, UserRole.SUPER_ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    """Administrative endpoint: approves or rejects a student data correction request."""
    correction = StudentService.review_data_correction(
        db=db,
        request_id=request_id,
        reviewer=current_user,
        approved=req.approved,
        review_notes=req.review_notes,
        correlation_id=correlation_id,
    )
    return ResponseEnvelope(data=StudentDataCorrectionResponse.model_validate(correction), correlation_id=correlation_id)
