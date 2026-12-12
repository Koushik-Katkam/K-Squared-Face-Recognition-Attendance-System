"""
K² FRS — Academic Core Domain Models.
Implements Departments, Cohorts, Terms, Subjects, Offerings, Groups, and Assignments.
"""

from datetime import date, datetime, timezone
import uuid
from typing import Optional, List
from sqlalchemy import (
    String,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    UniqueConstraint,
    Index,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.core.database import Base
from app.domain.enums import AcademicTerm, UserRole


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    firebase_uid: Mapped[Optional[str]] = mapped_column(String(128), unique=True, index=True, nullable=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[UserRole] = mapped_column(String(20), default=UserRole.FACULTY, nullable=False)
    # index=True matches migration 5c62dd2f0b7a (ix_users_department_id);
    # the model previously drifted from the migrated schema.
    department_id: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("departments.id"), nullable=True, index=True)
    student_id: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("students.id", ondelete="SET NULL"), nullable=True, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    token_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    department: Mapped[Optional["Department"]] = relationship("Department")
    faculty_profile: Mapped[Optional["Faculty"]] = relationship("Faculty", back_populates="user", uselist=False)
    student_profile = relationship("Student", foreign_keys=[student_id])


class Department(Base):
    __tablename__ = "departments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    code: Mapped[str] = mapped_column(String(20), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    cohorts: Mapped[List["Cohort"]] = relationship("Cohort", back_populates="department")
    subjects: Mapped[List["Subject"]] = relationship("Subject", back_populates="department")


class Cohort(Base):
    __tablename__ = "cohorts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    department_id: Mapped[str] = mapped_column(String(36), ForeignKey("departments.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(50), nullable=False)  # e.g., "CSE-2023-2027"
    admission_year: Mapped[int] = mapped_column(Integer, nullable=False)
    graduation_year: Mapped[int] = mapped_column(Integer, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    department: Mapped["Department"] = relationship("Department", back_populates="cohorts")
    students: Mapped[List["Student"]] = relationship("Student", back_populates="cohort")

    __table_args__ = (
        UniqueConstraint("department_id", "name", name="uq_cohort_dept_name"),
    )


class AcademicYear(Base):
    __tablename__ = "academic_years"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    year_code: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)  # e.g. "2026-2027"
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class Term(Base):
    __tablename__ = "terms"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    academic_year_id: Mapped[str] = mapped_column(String(36), ForeignKey("academic_years.id"), nullable=False)
    term_type: Mapped[AcademicTerm] = mapped_column(String(20), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    offerings: Mapped[List["SubjectOffering"]] = relationship("SubjectOffering", back_populates="term")


class Subject(Base):
    __tablename__ = "subjects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    code: Mapped[str] = mapped_column(String(20), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    department_id: Mapped[str] = mapped_column(String(36), ForeignKey("departments.id"), nullable=False)
    credits: Mapped[int] = mapped_column(Integer, default=3, nullable=False)

    department: Mapped["Department"] = relationship("Department", back_populates="subjects")
    offerings: Mapped[List["SubjectOffering"]] = relationship("SubjectOffering", back_populates="subject")


class SubjectOffering(Base):
    __tablename__ = "subject_offerings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    subject_id: Mapped[str] = mapped_column(String(36), ForeignKey("subjects.id"), nullable=False)
    term_id: Mapped[str] = mapped_column(String(36), ForeignKey("terms.id"), nullable=False)
    primary_cohort_id: Mapped[str] = mapped_column(String(36), ForeignKey("cohorts.id"), nullable=False)
    section: Mapped[str] = mapped_column(String(10), default="A", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    subject: Mapped["Subject"] = relationship("Subject", back_populates="offerings")
    term: Mapped["Term"] = relationship("Term", back_populates="offerings")
    faculty_assignments: Mapped[List["FacultyAssignment"]] = relationship("FacultyAssignment", back_populates="offering")
    approved_groups: Mapped[List["AuthorizedClassGroup"]] = relationship("AuthorizedClassGroup", back_populates="offering")

    __table_args__ = (
        UniqueConstraint("subject_id", "term_id", "primary_cohort_id", "section", name="uq_offering_identity"),
    )


class AuthorizedClassGroup(Base):
    """Explicitly approved joint-class group combining cohorts for an offering."""
    __tablename__ = "authorized_class_groups"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    offering_id: Mapped[str] = mapped_column(String(36), ForeignKey("subject_offerings.id"), nullable=False)
    group_name: Mapped[str] = mapped_column(String(100), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    offering: Mapped["SubjectOffering"] = relationship("SubjectOffering", back_populates="approved_groups")
    member_cohorts: Mapped[List["ClassGroupMemberCohort"]] = relationship("ClassGroupMemberCohort", back_populates="group")


class ClassGroupMemberCohort(Base):
    __tablename__ = "class_group_member_cohorts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    group_id: Mapped[str] = mapped_column(String(36), ForeignKey("authorized_class_groups.id"), nullable=False)
    cohort_id: Mapped[str] = mapped_column(String(36), ForeignKey("cohorts.id"), nullable=False)

    group: Mapped["AuthorizedClassGroup"] = relationship("AuthorizedClassGroup", back_populates="member_cohorts")
    cohort: Mapped["Cohort"] = relationship("Cohort")

    __table_args__ = (
        UniqueConstraint("group_id", "cohort_id", name="uq_group_cohort_membership"),
    )


class Faculty(Base):
    __tablename__ = "faculty"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), unique=True, nullable=False)
    employee_id: Mapped[str] = mapped_column(String(50), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(100), nullable=False)
    department_id: Mapped[str] = mapped_column(String(36), ForeignKey("departments.id"), nullable=False)

    user: Mapped["User"] = relationship("User", back_populates="faculty_profile")
    assignments: Mapped[List["FacultyAssignment"]] = relationship("FacultyAssignment", back_populates="faculty")


class FacultyAssignment(Base):
    """Server-side check: faculty must have effective assignment to teach/commit attendance."""
    __tablename__ = "faculty_assignments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    faculty_id: Mapped[str] = mapped_column(String(36), ForeignKey("faculty.id"), nullable=False)
    offering_id: Mapped[str] = mapped_column(String(36), ForeignKey("subject_offerings.id"), nullable=False)
    class_group_id: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("authorized_class_groups.id"), nullable=True)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    faculty: Mapped["Faculty"] = relationship("Faculty", back_populates="assignments")
    offering: Mapped["SubjectOffering"] = relationship("SubjectOffering", back_populates="faculty_assignments")

    __table_args__ = (
        Index("idx_faculty_assignment_effective", "faculty_id", "offering_id", "is_active"),
    )


class TimetableSlot(Base):
    """Weekly recurring class timetable schedule bound to an offering and faculty."""
    __tablename__ = "timetable_slots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    offering_id: Mapped[str] = mapped_column(String(36), ForeignKey("subject_offerings.id"), nullable=False)
    class_group_id: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("authorized_class_groups.id"), nullable=True)
    faculty_id: Mapped[str] = mapped_column(String(36), ForeignKey("faculty.id"), nullable=False)
    day_of_week: Mapped[int] = mapped_column(Integer, nullable=False)  # 0=Mon .. 6=Sun
    start_time: Mapped[str] = mapped_column(String(10), nullable=False)  # "09:00"
    end_time: Mapped[str] = mapped_column(String(10), nullable=False)    # "09:50"
    room_code: Mapped[str] = mapped_column(String(50), default="LH-101", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    __table_args__ = (
        Index("idx_timetable_offering_day", "offering_id", "day_of_week", "is_active"),
        Index("idx_timetable_faculty_day", "faculty_id", "day_of_week", "is_active"),
    )


class FacultySubstitution(Base):
    """Temporary delegated teaching authorization granting another faculty member access on substitution_date."""
    __tablename__ = "faculty_substitutions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    offering_id: Mapped[str] = mapped_column(String(36), ForeignKey("subject_offerings.id"), nullable=False)
    slot_id: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("timetable_slots.id"), nullable=True)
    original_faculty_id: Mapped[str] = mapped_column(String(36), ForeignKey("faculty.id"), nullable=False)
    substitute_faculty_id: Mapped[str] = mapped_column(String(36), ForeignKey("faculty.id"), nullable=False)
    substitution_date: Mapped[date] = mapped_column(Date, nullable=False)
    reason: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="APPROVED", nullable=False)  # APPROVED / CANCELLED
    approved_by_user_id: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    __table_args__ = (
        Index("idx_substitution_lookup", "substitute_faculty_id", "offering_id", "substitution_date", "status"),
        Index("idx_substitution_original", "original_faculty_id", "substitution_date", "status"),
    )


class TimetableException(Base):
    """Per-date class cancellation or rescheduling exception bound to an offering."""
    __tablename__ = "timetable_exceptions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    offering_id: Mapped[str] = mapped_column(String(36), ForeignKey("subject_offerings.id"), nullable=False)
    slot_id: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("timetable_slots.id"), nullable=True)
    exception_date: Mapped[date] = mapped_column(Date, nullable=False)
    exception_type: Mapped[str] = mapped_column(String(20), nullable=False)  # CANCELLED / RESCHEDULED
    rescheduled_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    rescheduled_start_time: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    rescheduled_end_time: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    rescheduled_room_code: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    reason: Mapped[str] = mapped_column(String(255), nullable=False)
    created_by_user_id: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    __table_args__ = (
        Index("idx_exception_offering_date", "offering_id", "exception_date"),
    )
