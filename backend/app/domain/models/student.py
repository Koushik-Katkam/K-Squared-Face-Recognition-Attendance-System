"""
K² FRS — Student Identity, Enrollment, and Template Profile Models.
Enforces institutional student identity and effective-dated enrollment truth.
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
    UniqueConstraint,
    CheckConstraint,
    Index,
    JSON,
    Integer,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.core.database import Base
from app.domain.enums import EnrollmentStatus, EnrollmentSubmissionStatus, StudentLifecycleStatus, BiometricDeletionStatus


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Student(Base):
    __tablename__ = "students"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    roll_number: Mapped[str] = mapped_column(String(50), unique=True, index=True, nullable=False)
    institutional_email: Mapped[Optional[str]] = mapped_column(String(255), unique=True, nullable=True)
    full_name: Mapped[str] = mapped_column(String(100), nullable=False)
    cohort_id: Mapped[str] = mapped_column(String(36), ForeignKey("cohorts.id"), nullable=False, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    lifecycle_status: Mapped[StudentLifecycleStatus] = mapped_column(
        String(20), default=StudentLifecycleStatus.ACTIVE, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, index=True)

    cohort = relationship("Cohort", back_populates="students")
    enrollments: Mapped[List["Enrollment"]] = relationship("Enrollment", back_populates="student")
    profiles: Mapped[List["EnrollmentProfile"]] = relationship("EnrollmentProfile", back_populates="student")
    corrections: Mapped[List["StudentDataCorrection"]] = relationship("StudentDataCorrection", back_populates="student")


class Enrollment(Base):
    """Effective-dated enrollment truth linking student to academic subject offering."""
    __tablename__ = "enrollments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    student_id: Mapped[str] = mapped_column(String(36), ForeignKey("students.id"), nullable=False)
    offering_id: Mapped[str] = mapped_column(String(36), ForeignKey("subject_offerings.id"), nullable=False)
    status: Mapped[EnrollmentStatus] = mapped_column(String(20), default=EnrollmentStatus.ACTIVE, nullable=False)
    effective_start: Mapped[date] = mapped_column(Date, nullable=False)
    effective_end: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    student: Mapped["Student"] = relationship("Student", back_populates="enrollments")

    __table_args__ = (
        UniqueConstraint("student_id", "offering_id", name="uq_student_offering_enrollment"),
        Index("idx_enrollment_effective", "offering_id", "status"),
    )


class EnrollmentProfile(Base):
    """
    Registered face embedding template for exact roster-scoped 1:N search.
    Stored with model provenance hash and embedding namespace.
    """
    __tablename__ = "enrollment_profiles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    student_id: Mapped[str] = mapped_column(String(36), ForeignKey("students.id"), nullable=False)
    model_artifact_id: Mapped[str] = mapped_column(String(64), nullable=False)  # e.g., SHA256 of recognizer
    embedding_namespace: Mapped[str] = mapped_column(String(50), nullable=False)  # e.g., "sface_128d_v1"
    embedding_dimension: Mapped[int] = mapped_column(default=128, nullable=False)
    provenance_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Normalized L2 embedding coordinates stored safely as JSON list of floats
    vector_data: Mapped[List[float]] = mapped_column(JSON, nullable=False)
    profile_version: Mapped[int] = mapped_column(default=1, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    student: Mapped["Student"] = relationship("Student", back_populates="profiles")

    __table_args__ = (
        Index("idx_profile_search", "student_id", "embedding_namespace", "is_active"),
    )


class EnrollmentSubmission(Base):
    """
    Staged student biometric enrollment submission for administrative verification.
    Follows strict lifecycle: PENDING_REVIEW -> APPROVED / REJECTED / RECAPTURE_REQUIRED / WITHDRAWN.
    Stored photographs reside in private access-controlled storage; never served publicly.
    """
    __tablename__ = "enrollment_submissions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    roll_number: Mapped[str] = mapped_column(String(50), nullable=False)
    full_name: Mapped[str] = mapped_column(String(100), nullable=False)
    institutional_email: Mapped[str] = mapped_column(String(255), nullable=False)
    department: Mapped[str] = mapped_column(String(100), nullable=False)
    academic_year: Mapped[str] = mapped_column(String(50), nullable=False)
    cohort_id: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("cohorts.id"), nullable=True)

    photo_storage_path: Mapped[str] = mapped_column(String(500), nullable=False)
    photo_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    photo_mime: Mapped[str] = mapped_column(String(50), nullable=False)

    status: Mapped[EnrollmentSubmissionStatus] = mapped_column(
        String(30), default=EnrollmentSubmissionStatus.PENDING_REVIEW, nullable=False
    )
    consent_revision: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    consent_acknowledged: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    rejection_reason: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)

    reviewed_by_user_id: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("users.id"), nullable=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    cohort = relationship("Cohort")
    reviewed_by = relationship("User")

    __table_args__ = (
        Index("idx_submission_status_created", "status", "created_at"),
        Index("idx_submission_roll", "roll_number"),
    )


class StudentDataCorrection(Base):
    """
    Formal student profile correction request.
    Audited lifecycle: PENDING -> APPROVED | REJECTED.
    """
    __tablename__ = "student_data_corrections"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    student_id: Mapped[str] = mapped_column(String(36), ForeignKey("students.id"), nullable=False)
    field_name: Mapped[str] = mapped_column(String(50), nullable=False)
    requested_value: Mapped[str] = mapped_column(String(255), nullable=False)
    current_value: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="PENDING", nullable=False, index=True)
    review_notes: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    reviewed_by_user_id: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("users.id"), nullable=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    student: Mapped["Student"] = relationship("Student", back_populates="corrections")
    reviewed_by = relationship("User")

    __table_args__ = (
        Index("idx_correction_student_status", "student_id", "status"),
        Index("idx_fk_student_data_corrections_student", "student_id"),
        Index("idx_fk_student_data_corrections_reviewed_by", "reviewed_by_user_id"),
    )


class BiometricDeletionRecord(Base):
    """
    Durable, auditable tracking of biometric asset purges (Section 4.1).
    Guarantees verified deletion from storage with bounded retries and no lost references.
    """
    __tablename__ = "biometric_deletion_records"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    student_id: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("students.id"), nullable=True, index=True)
    roll_number: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    target_type: Mapped[str] = mapped_column(String(50), nullable=False)  # "ENROLLMENT_PORTRAIT", "RAW_FRAME", "PROFILE_VECTORS"
    target_id: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_path: Mapped[str] = mapped_column(String(512), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default=BiometricDeletionStatus.PENDING.value, nullable=False, index=True)
    claim_token: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    last_error: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    requested_by_user_id: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("users.id"), nullable=True)
    confirmed_deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    student = relationship("Student")
    requested_by = relationship("User")

    __table_args__ = (
        CheckConstraint("student_id IS NOT NULL OR target_type = 'RAW_FRAME'", name="ck_del_student_or_frame"),
        Index("idx_biometric_del_status_attempt", "status", "attempt_count"),
    )



class BiometricConsentRevision(Base):
    """Immutable record of an individual grant or withdrawal for attendance recognition."""
    __tablename__ = "biometric_consent_revisions"

    student_id: Mapped[str] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    granted: Mapped[bool] = mapped_column(Boolean, nullable=False)
    notice_version: Mapped[str] = mapped_column(String(64), nullable=False)
    purpose: Mapped[str] = mapped_column(String(64), nullable=False)
    recorded_by: Mapped[str] = mapped_column(String(36), nullable=False)
    source: Mapped[str] = mapped_column(String(100), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
