"""
K² FRS — Academic Administration DTO Schemas.
"""

from datetime import date, datetime
from typing import Optional, List
from pydantic import BaseModel, ConfigDict, Field
from app.domain.enums import AcademicTerm, EnrollmentStatus, StudentLifecycleStatus


class DepartmentCreate(BaseModel):
    code: str = Field(..., max_length=20, examples=["CSE", "ECE"])
    name: str = Field(..., max_length=100)


class DepartmentUpdate(BaseModel):
    name: Optional[str] = Field(None, max_length=100)
    is_active: Optional[bool] = None


class DepartmentResponse(DepartmentCreate):
    model_config = ConfigDict(from_attributes=True)

    id: str
    is_active: bool


class CohortCreate(BaseModel):
    department_id: str
    name: str = Field(..., max_length=50, examples=["CSE-2023-2027"])
    admission_year: int
    graduation_year: int


class CohortUpdate(BaseModel):
    name: Optional[str] = Field(None, max_length=50)
    admission_year: Optional[int] = None
    graduation_year: Optional[int] = None
    is_active: Optional[bool] = None


class CohortResponse(CohortCreate):
    model_config = ConfigDict(from_attributes=True)

    id: str
    is_active: bool


class AcademicYearCreate(BaseModel):
    year_code: str = Field(..., max_length=20, examples=["2026-2027"])
    start_date: date
    end_date: date
    is_current: bool = False


class AcademicYearUpdate(BaseModel):
    year_code: Optional[str] = Field(None, max_length=20)
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    is_current: Optional[bool] = None


class AcademicYearResponse(AcademicYearCreate):
    model_config = ConfigDict(from_attributes=True)

    id: str


class TermCreate(BaseModel):
    academic_year_id: str
    term_type: AcademicTerm
    start_date: date
    end_date: date


class TermUpdate(BaseModel):
    status_reason: Optional[str] = Field(None, min_length=5, max_length=255)
    term_type: Optional[AcademicTerm] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    is_active: Optional[bool] = None


class TermResponse(TermCreate):
    model_config = ConfigDict(from_attributes=True)

    id: str
    is_active: bool


class SubjectCreate(BaseModel):
    code: str = Field(..., max_length=20, examples=["CS301"])
    name: str = Field(..., max_length=100)
    department_id: str
    credits: int = 3


class SubjectUpdate(BaseModel):
    code: Optional[str] = Field(None, max_length=20)
    name: Optional[str] = Field(None, max_length=100)
    credits: Optional[int] = None


class SubjectResponse(SubjectCreate):
    model_config = ConfigDict(from_attributes=True)

    id: str


class SubjectOfferingCreate(BaseModel):
    subject_id: str
    term_id: str
    primary_cohort_id: str
    section: str = "A"


class SubjectOfferingUpdate(BaseModel):
    section: Optional[str] = Field(None, max_length=10)
    is_active: Optional[bool] = None


class SubjectOfferingResponse(SubjectOfferingCreate):
    model_config = ConfigDict(from_attributes=True)

    id: str
    is_active: bool
    subject_code: Optional[str] = None
    subject_name: Optional[str] = None
    subjectName: Optional[str] = None
    cohort_name: Optional[str] = None
    cohort: Optional[str] = None
    enrolled_count: Optional[int] = None
    enrolledCount: Optional[int] = None


class AuthorizedClassGroupCreate(BaseModel):
    offering_id: str
    group_name: str
    cohort_ids: List[str] = Field(..., min_length=1)


class AuthorizedClassGroupResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    offering_id: str
    group_name: str
    is_active: bool
    member_cohort_ids: List[str]


class FacultyAssignmentCreate(BaseModel):
    faculty_id: str
    offering_id: str
    class_group_id: Optional[str] = None
    start_date: date
    end_date: date


class FacultyAssignmentUpdate(BaseModel):
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    is_active: Optional[bool] = None


class FacultyAssignmentResponse(FacultyAssignmentCreate):
    model_config = ConfigDict(from_attributes=True)

    id: str
    is_active: bool


class TimetableSlotCreate(BaseModel):
    offering_id: str
    class_group_id: Optional[str] = None
    faculty_id: str
    day_of_week: int = Field(..., ge=0, le=6)
    start_time: str = Field(..., min_length=4, max_length=10, examples=["09:00"])
    end_time: str = Field(..., min_length=4, max_length=10, examples=["09:50"])
    room_code: str = Field("LH-101", min_length=1, max_length=50)


class TimetableSlotUpdate(BaseModel):
    day_of_week: Optional[int] = Field(None, ge=0, le=6)
    start_time: Optional[str] = Field(None, min_length=4, max_length=10)
    end_time: Optional[str] = Field(None, min_length=4, max_length=10)
    room_code: Optional[str] = Field(None, min_length=1, max_length=50)
    is_active: Optional[bool] = None


class TimetableSlotResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    offering_id: str
    class_group_id: Optional[str] = None
    faculty_id: str
    day_of_week: int
    start_time: str
    end_time: str
    room_code: str
    is_active: bool


class FacultySubstitutionCreate(BaseModel):
    offering_id: str
    slot_id: Optional[str] = None
    original_faculty_id: str
    substitute_faculty_id: str
    substitution_date: date
    reason: str = Field(..., min_length=3, max_length=255)


class FacultySubstitutionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    offering_id: str
    slot_id: Optional[str] = None
    original_faculty_id: str
    substitute_faculty_id: str
    substitution_date: date
    reason: str
    status: str


class TimetableExceptionCreate(BaseModel):
    offering_id: str
    slot_id: Optional[str] = None
    exception_date: date
    exception_type: str = Field(..., pattern="^(CANCELLED|RESCHEDULED)$")
    rescheduled_date: Optional[date] = None
    rescheduled_start_time: Optional[str] = None
    rescheduled_end_time: Optional[str] = None
    rescheduled_room_code: Optional[str] = None
    reason: str = Field(..., min_length=3, max_length=255)


class TimetableExceptionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    offering_id: str
    slot_id: Optional[str] = None
    exception_date: date
    exception_type: str
    rescheduled_date: Optional[date] = None
    rescheduled_start_time: Optional[str] = None
    rescheduled_end_time: Optional[str] = None
    rescheduled_room_code: Optional[str] = None
    reason: str


class FacultyScheduleEntry(BaseModel):
    slot_id: Optional[str] = None
    offering_id: str
    subject_code: str
    subject_name: str
    section: str
    scheduled_date: date
    day_of_week: int
    start_time: str
    end_time: str
    room_code: str
    schedule_status: str  # SCHEDULED, SUBSTITUTE_DUTY, SUBSTITUTED_OUT, RESCHEDULED, CANCELLED
    notes: Optional[str] = None


class StudentCreate(BaseModel):
    roll_number: str = Field(..., max_length=50)
    institutional_email: Optional[str] = None
    full_name: str = Field(..., max_length=100)
    cohort_id: str


class StudentResponse(StudentCreate):
    model_config = ConfigDict(from_attributes=True)

    id: str
    is_active: bool
    lifecycle_status: StudentLifecycleStatus = StudentLifecycleStatus.ACTIVE


class StudentLifecycleUpdate(BaseModel):
    status: StudentLifecycleStatus
    reason: str = Field(..., min_length=5, max_length=500)


class StudentUpdate(BaseModel):
    full_name: Optional[str] = Field(None, max_length=100)
    roll_number: Optional[str] = Field(None, max_length=50)
    institutional_email: Optional[str] = None
    cohort_id: Optional[str] = None
    department_code: Optional[str] = None
    academic_year: Optional[str] = None
    lifecycle_status: Optional[StudentLifecycleStatus] = None
    is_active: Optional[bool] = None


class CohortRolloverRequest(BaseModel):
    from_cohort_id: str
    to_cohort_id: str
    reason: str = Field(..., min_length=5, max_length=500)


class CohortRolloverResponse(BaseModel):
    from_cohort_id: str
    to_cohort_id: str
    promoted_count: int
    timestamp: datetime


class EnrollmentCreate(BaseModel):
    student_id: str
    offering_id: str
    effective_start: date
    effective_end: Optional[date] = None


class EnrollmentResponse(EnrollmentCreate):
    model_config = ConfigDict(from_attributes=True)

    id: str
    status: EnrollmentStatus
