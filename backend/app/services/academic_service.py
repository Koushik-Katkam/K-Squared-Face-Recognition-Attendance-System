"""
K² FRS — Academic Administration & Eligibility Service.
"""

from datetime import date, datetime, timezone, timedelta, time
import hashlib
import hmac
import math
from typing import List, Optional
from sqlalchemy import select, and_, or_, delete, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.core.config import settings
from app.core.errors import BusinessRuleViolationError, PermissionDeniedError, ResourceNotFoundError
from app.domain.enums import EnrollmentStatus, UserRole, StudentLifecycleStatus, AuditAction, EnrollmentSubmissionStatus
from app.domain.models.academic import (
    User,
    Department,
    Cohort,
    AcademicYear,
    Term,
    Subject,
    SubjectOffering,
    AuthorizedClassGroup,
    ClassGroupMemberCohort,
    Faculty,
    FacultyAssignment,
    TimetableSlot,
    FacultySubstitution,
    TimetableException,
)
from app.domain.models.student import Student, Enrollment, EnrollmentProfile, EnrollmentSubmission
from app.domain.models.audit import AuditEvent
from app.services.consent_service import NOTICE_VERSION, PURPOSE, current_consents
from app.domain.models.student import BiometricConsentRevision


def utc_now() -> datetime:
    return datetime.now(timezone.utc)
from app.schemas.academic import (
    DepartmentCreate,
    DepartmentUpdate,
    CohortCreate,
    CohortUpdate,
    AcademicYearCreate,
    AcademicYearUpdate,
    TermCreate,
    TermUpdate,
    SubjectCreate,
    SubjectUpdate,
    SubjectOfferingCreate,
    SubjectOfferingUpdate,
    AuthorizedClassGroupCreate,
    FacultyAssignmentCreate,
    TimetableSlotCreate,
    TimetableSlotUpdate,
    FacultySubstitutionCreate,
    TimetableExceptionCreate,
    FacultyScheduleEntry,
    StudentCreate,
    StudentUpdate,
    EnrollmentCreate,
)


class AcademicService:

    @staticmethod
    def create_department(db: Session, data: DepartmentCreate) -> Department:
        dept = Department(code=data.code.upper(), name=data.name)
        db.add(dept)
        db.flush()
        return dept

    @staticmethod
    def get_departments(db: Session) -> List[Department]:
        result = db.execute(select(Department).order_by(Department.code))
        return list(result.scalars().all())

    @staticmethod
    def create_cohort(db: Session, data: CohortCreate, user: Optional[User] = None) -> Cohort:
        if user and user.role == UserRole.ADMIN:
            if not user.department_id:
                raise PermissionDeniedError(
                    message="Access denied: Department administrator has no assigned department.",
                    reason_code="DEPARTMENT_ACCESS_RESTRICTED",
                )
            if data.department_id != user.department_id:
                raise PermissionDeniedError(
                    message="Access denied: Department administrator cannot create cohorts in another department.",
                    reason_code="DEPARTMENT_ACCESS_RESTRICTED",
                )
        cohort = Cohort(**data.model_dump())
        db.add(cohort)
        db.flush()
        return cohort

    @staticmethod
    def get_cohorts(db: Session, department_id: Optional[str] = None, user: Optional[User] = None) -> List[Cohort]:
        stmt = select(Cohort).order_by(Cohort.name)
        if user and user.role == UserRole.ADMIN:
            if not user.department_id:
                raise PermissionDeniedError(
                    message="Access denied: Department administrator has no assigned department.",
                    reason_code="DEPARTMENT_ACCESS_RESTRICTED",
                )
            if department_id and department_id != user.department_id:
                raise PermissionDeniedError(
                    message="Access denied: Department administrator cannot access cohorts of another department.",
                    reason_code="DEPARTMENT_ACCESS_RESTRICTED",
                )
            stmt = stmt.where(Cohort.department_id == user.department_id)
        elif department_id:
            stmt = stmt.where(Cohort.department_id == department_id)
        result = db.execute(stmt)
        return list(result.scalars().all())

    @staticmethod
    def create_academic_year(db: Session, data: AcademicYearCreate) -> AcademicYear:
        year = AcademicYear(**data.model_dump())
        db.add(year)
        db.flush()
        return year

    @staticmethod
    def get_academic_years(db: Session) -> List[AcademicYear]:
        result = db.execute(select(AcademicYear).order_by(AcademicYear.year_code.desc()))
        return list(result.scalars().all())

    @staticmethod
    def create_term(db: Session, data: TermCreate) -> Term:
        term = Term(**data.model_dump())
        db.add(term)
        db.flush()
        return term

    @staticmethod
    def get_terms(db: Session) -> List[Term]:
        result = db.execute(select(Term).order_by(Term.start_date.desc()))
        return list(result.scalars().all())

    @staticmethod
    def create_subject(db: Session, data: SubjectCreate, user: Optional[User] = None) -> Subject:
        if user and user.role == UserRole.ADMIN:
            if not user.department_id:
                raise PermissionDeniedError(
                    message="Access denied: Department administrator has no assigned department.",
                    reason_code="DEPARTMENT_ACCESS_RESTRICTED",
                )
            if data.department_id != user.department_id:
                raise PermissionDeniedError(
                    message="Access denied: Department administrator cannot create subjects in another department.",
                    reason_code="DEPARTMENT_ACCESS_RESTRICTED",
                )
        subject = Subject(
            code=data.code.upper(),
            name=data.name,
            department_id=data.department_id,
            credits=data.credits,
        )
        db.add(subject)
        db.flush()
        return subject

    @staticmethod
    def get_subjects(db: Session, department_id: Optional[str] = None, user: Optional[User] = None) -> List[Subject]:
        stmt = select(Subject).order_by(Subject.code)
        if user and user.role == UserRole.ADMIN:
            if not user.department_id:
                raise PermissionDeniedError(
                    message="Access denied: Department administrator has no assigned department.",
                    reason_code="DEPARTMENT_ACCESS_RESTRICTED",
                )
            if department_id and department_id != user.department_id:
                raise PermissionDeniedError(
                    message="Access denied: Department administrator cannot access subjects of another department.",
                    reason_code="DEPARTMENT_ACCESS_RESTRICTED",
                )
            stmt = stmt.where(Subject.department_id == user.department_id)
        elif department_id:
            stmt = stmt.where(Subject.department_id == department_id)
        result = db.execute(stmt)
        return list(result.scalars().all())

    @staticmethod
    def create_offering(db: Session, data: SubjectOfferingCreate, user: Optional[User] = None) -> SubjectOffering:
        if user and user.role == UserRole.ADMIN:
            if not user.department_id:
                raise PermissionDeniedError(
                    message="Access denied: Department administrator has no assigned department.",
                    reason_code="DEPARTMENT_ACCESS_RESTRICTED",
                )
            subject = db.get(Subject, data.subject_id)
            if not subject or subject.department_id != user.department_id:
                raise PermissionDeniedError(
                    message="Access denied: Department administrator cannot create offerings for subjects in another department.",
                    reason_code="DEPARTMENT_ACCESS_RESTRICTED",
                )
        offering = SubjectOffering(**data.model_dump())
        db.add(offering)
        db.flush()
        return offering

    @staticmethod
    def get_offerings(db: Session, user: Optional[User] = None) -> List[SubjectOffering]:
        stmt = select(SubjectOffering).order_by(SubjectOffering.id.desc())
        if user and user.role == UserRole.ADMIN:
            if not user.department_id:
                raise PermissionDeniedError(
                    message="Access denied: Department administrator has no assigned department.",
                    reason_code="DEPARTMENT_ACCESS_RESTRICTED",
                )
            stmt = stmt.join(Subject, SubjectOffering.subject_id == Subject.id).where(Subject.department_id == user.department_id)
        result = db.execute(stmt)
        return list(result.scalars().all())

    @staticmethod
    def get_offering_class_pack(
        db: Session,
        offering_id: str,
        user: User,
        correlation_id: Optional[str] = None,
        requested_namespace: Optional[str] = None,
    ) -> dict:
        """
        Builds an authentic, authorized offline class database pack for mobile caching (MOB-05, Section 4.4).
        Enforces strict deny-by-default role checks, department isolation, HMAC integrity verification,
        pack expiration, and audit logging.
        """
        # 1. Explicit deny-by-default authorization
        if user.role not in (UserRole.SUPER_ADMIN, UserRole.ADMIN, UserRole.FACULTY, UserRole.SUB_ADMIN):
            raise PermissionDeniedError(
                message="Access denied: Biometric class pack distribution is strictly restricted to assigned faculty and academic administrators.",
                reason_code="ROLE_NOT_AUTHORIZED_FOR_BIOMETRIC_DISTRIBUTION",
            )
        if not settings.PHOTO_CAPTURE_ENABLED:
            raise BusinessRuleViolationError(
                message="Offline biometric class packs are disabled when PHOTO_CAPTURE_ENABLED is false.",
                reason_code="PHOTO_CAPTURE_DISABLED",
            )

        offering = db.get(SubjectOffering, offering_id)
        if not offering:
            raise ResourceNotFoundError(resource="SubjectOffering", identifier=offering_id)

        subject = db.get(Subject, offering.subject_id)
        if not subject:
            raise ResourceNotFoundError(resource="Subject", identifier=offering.subject_id)

        # 2. Department administrator restriction: strictly within their assigned department
        if user.role == UserRole.ADMIN:
            if not user.department_id or user.department_id != subject.department_id:
                raise PermissionDeniedError(
                    message="Access denied: Department administrator cannot download class packs outside their assigned department.",
                    reason_code="DEPARTMENT_ACCESS_RESTRICTED",
                )

        # 3. Faculty restriction: strictly actively assigned offerings with valid date range
        if user.role in (UserRole.FACULTY, UserRole.SUB_ADMIN):
            faculty = db.query(Faculty).filter_by(user_id=user.id).first()
            if not faculty:
                raise PermissionDeniedError(
                    message="Faculty profile not found.",
                    reason_code="FACULTY_NOT_FOUND",
                )
            assigned_offering_ids = {a.offering_id for a in faculty.assignments if a.is_active}
            if offering_id not in assigned_offering_ids:
                raise PermissionDeniedError(
                    message="Not authorized to download class pack for unassigned offering.",
                    reason_code="OFFERING_ACCESS_RESTRICTED",
                )
            today = settings.campus_today()
            effective_assignment = any(
                a.is_active and a.offering_id == offering_id and a.start_date <= today <= a.end_date
                for a in faculty.assignments
            )
            if not effective_assignment:
                raise PermissionDeniedError(
                    message="Faculty assignment for this offering is not currently effective for today's date.",
                    reason_code="ASSIGNMENT_DATE_OUT_OF_RANGE",
                )

        term = db.get(Term, offering.term_id)
        ay = db.get(AcademicYear, term.academic_year_id) if term else None
        year_str = ay.year_code if ay else "2026-2027"
        dept = db.get(Department, subject.department_id) if subject and subject.department_id else None
        cohort = db.get(Cohort, offering.primary_cohort_id)

        from sqlalchemy import or_
        from app.domain.models.model_registry import ModelArtifact
        from app.worker.adapters.recognizer_adapter import RecognizerAdapter

        today = settings.campus_today()
        enrollments = db.query(Enrollment).filter(
            Enrollment.offering_id == offering_id,
            Enrollment.status == EnrollmentStatus.ACTIVE,
            Enrollment.effective_start <= today,
            or_(Enrollment.effective_end.is_(None), Enrollment.effective_end >= today),
        ).all()

        student_ids = [e.student_id for e in enrollments]
        students = db.query(Student).filter(
            Student.id.in_(student_ids),
            Student.is_active == True,
            Student.lifecycle_status == StudentLifecycleStatus.ACTIVE,
        ).all() if student_ids else []

        now = utc_now()
        expires_at = now + timedelta(hours=24)

        from app.worker.adapters.arcface_adapter import ArcFaceMobileNetRecognizer
        # Bind the requested namespace to one known artifact digest and vector contract.
        embedding_namespace = requested_namespace or RecognizerAdapter.DEFAULT_NAMESPACE
        contracts = {
            ns: (digest, RecognizerAdapter.DEFAULT_EMBEDDING_DIM,
                 RecognizerAdapter.DEFAULT_FILENAME if digest == RecognizerAdapter.DEFAULT_MODEL_HASH else RecognizerAdapter.FINETUNED_FILENAME)
            for digest, ns in RecognizerAdapter.APPROVED_HASHES.items()
        }
        contracts["mobilefacenet_512d_v1"] = (
            ArcFaceMobileNetRecognizer.MODEL_HASH, ArcFaceMobileNetRecognizer.DIMENSION,
            ArcFaceMobileNetRecognizer.DEFAULT_FILENAME,
        )
        if embedding_namespace not in contracts:
            raise BusinessRuleViolationError(message="Unsupported offline embedding namespace.", reason_code="MODEL_NAMESPACE_UNSUPPORTED")
        model_artifact_hash, dimension, filename = contracts[embedding_namespace]
        model_artifact_id = filename.removesuffix(".onnx")
        approved_recognition_artifact = db.scalar(select(ModelArtifact).where(
            ModelArtifact.task == "RECOGNITION", ModelArtifact.approval_status == "APPROVED",
            ModelArtifact.sha256_hash == model_artifact_hash, ModelArtifact.embedding_dimension == dimension,
        ))
        consents = {
            record.student_id: record for record in db.scalars(
                current_consents().where(BiometricConsentRevision.student_id.in_(student_ids))
            )
        }

        students_data = []
        total_embeddings = 0
        for s in students:
            consent = consents.get(s.id)
            granted = bool(consent and consent.granted and consent.notice_version == NOTICE_VERSION and consent.purpose == PURPOSE)
            embeddings_map = {}
            max_profile_version = 0
            if granted and approved_recognition_artifact:
                for profile in sorted(s.profiles, key=lambda p: (p.profile_version, p.created_at, p.id), reverse=True):
                    vector = profile.vector_data
                    if (profile.is_active and profile.provenance_verified and profile.model_artifact_id == model_artifact_hash
                            and profile.embedding_namespace == embedding_namespace
                            and profile.embedding_dimension == dimension
                            and isinstance(vector, list) and len(vector) == dimension
                            and all(type(v) in (int, float) and -1.0 <= v <= 1.0 for v in vector)
                            and math.isclose(math.hypot(*vector), 1.0, abs_tol=0.001)):
                        embeddings_map[embedding_namespace] = vector
                        max_profile_version = profile.profile_version
                        total_embeddings += 1
                        break

            students_data.append({
                "student_id": s.id,
                "roll_number": s.roll_number,
                "full_name": s.full_name,
                "department": dept.code if dept else (cohort.name.split("-")[0] if cohort and cohort.name else "UNASSIGNED"),
                "academic_year": year_str,
                "section": offering.section,
                "biometric_consent_active": granted,
                "consent_revision": consent.revision if consent else 0,
                "profile_version": max_profile_version,
                "portrait_base64": "",
                "embeddings": embeddings_map,
            })

        dept_code = dept.code if dept else (cohort.name.split("-")[0] if cohort and cohort.name else "UNASSIGNED")
        subj_code = subject.code
        subj_name = subject.name

        # 4. Complete canonical pack assembly & asymmetric ECDSA P-256 signature (NEW-32, NEW-49)
        from app.core.class_pack_crypto import canonical_pack_bytes, sign_class_pack

        pack_payload = {
            "schema_version": "1.0.0",
            "pack_id": offering.id,
            "offering_id": offering.id,
            "faculty_id": user.id,
            "title": f"B.Tech {dept_code} — {subj_code}",
            "department": dept_code,
            "academic_year": year_str,
            "section": f"Section {offering.section}",
            "subject_code": subj_code,
            "subject_name": subj_name,
            "enrolled_student_count": len(students_data),
            "embeddings_count": total_embeddings,
            "size_bytes": 0,
            "model_artifact_id": model_artifact_id,
            "model_artifact_hash": model_artifact_hash,
            "embedding_namespace": embedding_namespace,
            "consent_version": NOTICE_VERSION,
            "issued_at": now.isoformat(),
            "expires_at": expires_at.isoformat(),
            "students": students_data,
        }
        # Measure actual UTF-8 serialized byte size cleanly (converges in <= 2 passes)
        for _ in range(3):
            measured = len(canonical_pack_bytes(pack_payload))
            if pack_payload["size_bytes"] == measured:
                break
            pack_payload["size_bytes"] = measured

        canonical_bytes = canonical_pack_bytes(pack_payload)
        integrity_hmac = hmac.new(settings.SECRET_KEY.encode("utf-8"), canonical_bytes, hashlib.sha256).hexdigest()
        signature = sign_class_pack(pack_payload)

        # 5. Audit trail emission for biometric data export (Section 4.4)
        audit = AuditEvent(
            session_id=None,
            actor_id=user.id,
            action=AuditAction.CLASS_PACK_EXPORTED,
            reason=f"Class pack downloaded for offering {offering.id} ({subj_code}) by {UserRole(user.role).value} {user.email}",
            before_state={"offering_id": offering.id, "subject_code": subj_code},
            after_state={
                "student_count": len(students_data),
                "embeddings_count": total_embeddings,
                "expires_at": expires_at.isoformat(),
                "integrity_hmac": integrity_hmac[:16],
                "signature_prefix": signature[:16],
            },
            correlation_id=correlation_id or "audit-class-pack-export",
            timestamp=now,
        )
        db.add(audit)
        db.flush()

        pack_payload["signature_algorithm"] = "ECDSA-P256-SHA256"
        pack_payload["signature"] = signature
        pack_payload["integrity_hmac_sha256"] = integrity_hmac
        return pack_payload

    @staticmethod
    def create_authorized_group(db: Session, data: AuthorizedClassGroupCreate) -> AuthorizedClassGroup:
        group = AuthorizedClassGroup(
            offering_id=data.offering_id,
            group_name=data.group_name,
        )
        db.add(group)
        db.flush()

        for c_id in data.cohort_ids:
            member = ClassGroupMemberCohort(group_id=group.id, cohort_id=c_id)
            db.add(member)
        db.flush()
        return group

    @staticmethod
    def get_groups(db: Session) -> List[AuthorizedClassGroup]:
        result = db.execute(select(AuthorizedClassGroup).order_by(AuthorizedClassGroup.group_name))
        return list(result.scalars().all())

    @staticmethod
    def assign_faculty(db: Session, data: FacultyAssignmentCreate) -> FacultyAssignment:
        if data.end_date < data.start_date:
            raise BusinessRuleViolationError(
                message="Assignment end_date cannot precede start_date.",
                reason_code="INVALID_ASSIGNMENT_DATE_WINDOW",
            )
        assignment = FacultyAssignment(**data.model_dump())
        db.add(assignment)
        db.flush()
        return assignment

    @staticmethod
    def update_faculty_assignment(
        db: Session,
        assignment_id: str,
        start_date: Optional[date],
        end_date: Optional[date],
        is_active: Optional[bool],
        user: User,
        correlation_id: Optional[str] = None,
    ) -> FacultyAssignment:
        """
        Safely updates faculty assignment validity date window or active status with RBAC and audit trail.
        """
        if user.role not in (UserRole.SUPER_ADMIN, UserRole.ADMIN, UserRole.DEVELOPER):
            raise PermissionDeniedError(
                message="Administrator role required to update faculty teaching assignments.",
                reason_code="INSUFFICIENT_PERMISSIONS",
            )

        assignment = db.get(FacultyAssignment, assignment_id)
        if not assignment:
            raise ResourceNotFoundError(resource="FacultyAssignment", identifier=assignment_id)

        offering = db.get(SubjectOffering, assignment.offering_id)
        subject = db.get(Subject, offering.subject_id) if offering else None
        if user.role == UserRole.ADMIN and user.department_id and subject and subject.department_id != user.department_id:
            raise PermissionDeniedError(
                message="Department administrator cannot modify assignments outside their department.",
                reason_code="DEPARTMENT_ACCESS_RESTRICTED",
            )

        new_start = start_date if start_date is not None else assignment.start_date
        new_end = end_date if end_date is not None else assignment.end_date
        if new_end < new_start:
            raise BusinessRuleViolationError(
                message="Assignment end_date cannot precede start_date.",
                reason_code="INVALID_ASSIGNMENT_DATE_WINDOW",
            )

        before_state = {
            "start_date": assignment.start_date.isoformat(),
            "end_date": assignment.end_date.isoformat(),
            "is_active": assignment.is_active,
        }
        assignment.start_date = new_start
        assignment.end_date = new_end
        if is_active is not None:
            assignment.is_active = is_active

        db.add(
            AuditEvent(
                session_id=None,
                actor_id=user.id,
                action=AuditAction.ASSIGNMENT_UPDATED,
                reason=f"Updated teaching assignment {assignment.id} validity window to {new_start}..{new_end}",
                before_state=before_state,
                after_state={
                    "start_date": assignment.start_date.isoformat(),
                    "end_date": assignment.end_date.isoformat(),
                    "is_active": assignment.is_active,
                },
                correlation_id=correlation_id or f"asg-upd-{assignment.id}",
                timestamp=utc_now(),
            )
        )
        db.flush()
        return assignment

    @staticmethod
    def get_faculty_assignments(db: Session) -> List[FacultyAssignment]:
        result = db.execute(select(FacultyAssignment).order_by(FacultyAssignment.start_date.desc()))
        return list(result.scalars().all())

    @staticmethod
    def verify_faculty_assignment(
        db: Session,
        faculty_id: str,
        offering_id: str,
        class_group_id: Optional[str] = None,
        check_date: Optional[date] = None,
        slot_id: Optional[str] = None,
    ) -> FacultyAssignment:
        """
        Server-side authorization invariant:
        Validates faculty is actively assigned to the offering/group on check_date.
        """
        target_date = check_date or settings.campus_today()
        stmt = select(FacultyAssignment).where(
            and_(
                FacultyAssignment.faculty_id == faculty_id,
                FacultyAssignment.offering_id == offering_id,
                FacultyAssignment.is_active == True,
                FacultyAssignment.start_date <= target_date,
                FacultyAssignment.end_date >= target_date,
            )
        )
        if class_group_id:
            stmt = stmt.where(FacultyAssignment.class_group_id == class_group_id)

        result = db.execute(stmt)
        assignment = result.scalars().first()
        if assignment:
            return assignment

        # Check temporary delegated teaching authorization via approved FacultySubstitution
        sub_stmt = select(FacultySubstitution).where(
            and_(
                FacultySubstitution.substitute_faculty_id == faculty_id,
                FacultySubstitution.offering_id == offering_id,
                FacultySubstitution.substitution_date == target_date,
                FacultySubstitution.status == "APPROVED",
            )
        )
        if slot_id:
            sub_stmt = sub_stmt.where(FacultySubstitution.slot_id.is_(None) | (FacultySubstitution.slot_id == slot_id))
        substitution = db.scalars(sub_stmt.limit(1)).first()
        if substitution:
            return substitution

        raise PermissionDeniedError(
            message="Faculty member does not possess active, effective assignment or substitution for this academic offering on this date.",
            reason_code="FACULTY_NOT_ASSIGNED",
        )

    @staticmethod
    def create_student(db: Session, data: StudentCreate, user: Optional[User] = None) -> Student:
        if user and user.role == UserRole.ADMIN:
            if not user.department_id:
                raise PermissionDeniedError(
                    message="Access denied: Department administrator has no assigned department.",
                    reason_code="DEPARTMENT_ACCESS_RESTRICTED",
                )
            cohort = db.get(Cohort, data.cohort_id)
            if not cohort or cohort.department_id != user.department_id:
                raise PermissionDeniedError(
                    message="Access denied: Department administrator cannot register students into another department's cohort.",
                    reason_code="DEPARTMENT_ACCESS_RESTRICTED",
                )
        student = Student(**data.model_dump())
        db.add(student)
        db.flush()
        return student

    @staticmethod
    def get_students(db: Session, limit: int = 100) -> List[Student]:
        result = db.execute(select(Student).order_by(Student.roll_number).limit(limit))
        return list(result.scalars().all())

    @staticmethod
    def get_students_scoped(
        db: Session,
        user: Optional[User] = None,
        cohort_id: Optional[str] = None,
        limit: int = 100,
    ) -> List[Student]:
        """
        Retrieves students adhering to strict object-level authorization scopes:
        - DEVELOPER / SUPER_ADMIN: Campus-wide institutional scope across all cohorts and departments.
        - ADMIN: Department-scoped strictly to cohorts in the administrator's assigned department.
        - FACULTY / SUB_ADMIN: Scoped strictly to cohorts and enrollments in subjects actively assigned to the instructor.
        - STUDENT: Self-scoped strictly to the logged-in student's identity.
        """
        if user is None or user.role in (UserRole.DEVELOPER, UserRole.SUPER_ADMIN):
            stmt = select(Student)
            if cohort_id:
                stmt = stmt.where(Student.cohort_id == cohort_id)
            result = db.execute(stmt.order_by(Student.roll_number).limit(limit))
            return list(result.scalars().all())

        if user.role == UserRole.ADMIN:
            if not user.department_id:
                raise PermissionDeniedError(
                    message="Access denied: Department administrator has no assigned department.",
                    reason_code="DEPARTMENT_ACCESS_RESTRICTED",
                )
            stmt = select(Student).join(Cohort, Student.cohort_id == Cohort.id)
            if cohort_id:
                cohort = db.get(Cohort, cohort_id)
                if not cohort or cohort.department_id != user.department_id:
                    raise PermissionDeniedError(
                        message="Access denied: Department administrator cannot access students in another department's cohort.",
                        reason_code="DEPARTMENT_ACCESS_RESTRICTED",
                    )
                stmt = stmt.where(Student.cohort_id == cohort_id)
            else:
                stmt = stmt.where(Cohort.department_id == user.department_id)
            result = db.execute(stmt.order_by(Student.roll_number).limit(limit))
            return list(result.scalars().all())

        if user.role == UserRole.STUDENT:
            stmt = select(Student).where(Student.institutional_email == user.email)
            result = db.execute(stmt.limit(1))
            return list(result.scalars().all())

        if user.role in (UserRole.FACULTY, UserRole.SUB_ADMIN):
            faculty = db.execute(select(Faculty).where(Faculty.user_id == user.id)).scalar_one_or_none()
            if not faculty:
                raise PermissionDeniedError(
                    message="Authenticated user does not possess an active faculty profile.",
                    reason_code="FACULTY_PROFILE_NOT_FOUND",
                )

            # Active faculty assignments
            today = settings.campus_today()
            assignments = list(
                db.execute(
                    select(FacultyAssignment).where(
                        and_(
                            FacultyAssignment.faculty_id == faculty.id,
                            FacultyAssignment.is_active == True,
                            FacultyAssignment.start_date <= today,
                            FacultyAssignment.end_date >= today,
                        )
                    )
                ).scalars().all()
            )
            assigned_offering_ids = [a.offering_id for a in assignments]
            if not assigned_offering_ids:
                return []

            # Cohorts associated with these offerings via authorized class groups
            assigned_cohort_ids = list(
                db.execute(
                    select(ClassGroupMemberCohort.cohort_id)
                    .join(AuthorizedClassGroup, ClassGroupMemberCohort.group_id == AuthorizedClassGroup.id)
                    .where(AuthorizedClassGroup.offering_id.in_(assigned_offering_ids))
                ).scalars().all()
            )

            # Students directly enrolled in these offerings
            enrolled_student_ids = list(
                db.execute(
                    select(Enrollment.student_id).where(
                        and_(
                            Enrollment.offering_id.in_(assigned_offering_ids),
                            Enrollment.status == EnrollmentStatus.ACTIVE,
                        )
                    )
                ).scalars().all()
            )

            # If a specific cohort_id is requested, verify faculty is assigned to it
            if cohort_id:
                if cohort_id not in assigned_cohort_ids:
                    # Check if any directly enrolled students belong to this cohort
                    cohort_enrolled = db.execute(
                        select(Student.id).where(
                            and_(
                                Student.cohort_id == cohort_id,
                                Student.id.in_(enrolled_student_ids),
                            )
                        ).limit(1)
                    ).scalar_one_or_none()
                    if not cohort_enrolled:
                        raise PermissionDeniedError(
                            message="Instructor is not authorized to access students in this cohort.",
                            reason_code="COHORT_NOT_ASSIGNED",
                        )
                stmt = select(Student).where(
                    and_(
                        Student.cohort_id == cohort_id,
                        (Student.cohort_id.in_(assigned_cohort_ids) | Student.id.in_(enrolled_student_ids)),
                    )
                )
            else:
                stmt = select(Student).where(
                    (Student.cohort_id.in_(assigned_cohort_ids) | Student.id.in_(enrolled_student_ids))
                )

            result = db.execute(stmt.order_by(Student.roll_number).limit(limit))
            return list(result.scalars().all())

        raise PermissionDeniedError(
            message="Role not authorized to access student directory.",
            reason_code="ROLE_NOT_AUTHORIZED",
        )

    @staticmethod
    def enroll_student(db: Session, data: EnrollmentCreate) -> Enrollment:
        enrollment = Enrollment(**data.model_dump())
        db.add(enrollment)
        db.flush()
        return enrollment

    @staticmethod
    def update_department(db: Session, dept_id: str, data: DepartmentUpdate) -> Department:
        dept = db.get(Department, dept_id)
        if not dept:
            raise ResourceNotFoundError(resource="Department", identifier=dept_id)
        if data.name is not None:
            dept.name = data.name
        if data.is_active is not None:
            dept.is_active = data.is_active
        db.flush()
        return dept

    @staticmethod
    def update_cohort(db: Session, cohort_id: str, data: CohortUpdate, user: Optional[User] = None) -> Cohort:
        cohort = db.get(Cohort, cohort_id)
        if not cohort:
            raise ResourceNotFoundError(resource="Cohort", identifier=cohort_id)
        if user and user.role == UserRole.ADMIN:
            if not user.department_id or cohort.department_id != user.department_id:
                raise PermissionDeniedError(
                    message="Access denied: Department administrator cannot update cohorts in another department.",
                    reason_code="DEPARTMENT_ACCESS_RESTRICTED",
                )
        if data.name is not None:
            cohort.name = data.name
        if data.admission_year is not None:
            cohort.admission_year = data.admission_year
        if data.graduation_year is not None:
            cohort.graduation_year = data.graduation_year
        if data.is_active is not None:
            cohort.is_active = data.is_active
        db.flush()
        return cohort

    @staticmethod
    def update_academic_year(db: Session, year_id: str, data: AcademicYearUpdate) -> AcademicYear:
        ay = db.get(AcademicYear, year_id)
        if not ay:
            raise ResourceNotFoundError(resource="AcademicYear", identifier=year_id)
        if data.year_code is not None:
            ay.year_code = data.year_code
        if data.start_date is not None:
            ay.start_date = data.start_date
        if data.end_date is not None:
            ay.end_date = data.end_date
        if data.is_current is not None:
            ay.is_current = data.is_current
        db.flush()
        return ay

    @staticmethod
    def _lock_term(db: Session, term_id: str, *, exclusive: bool) -> None:
        if db.get_bind().dialect.name == "postgresql":
            statement = (
                "SELECT pg_advisory_xact_lock(16308, hashtext(:term_id))" if exclusive
                else "SELECT pg_advisory_xact_lock_shared(16308, hashtext(:term_id))"
            )
            db.execute(text(statement), {"term_id": term_id})

    @staticmethod
    def require_open_term(db: Session, offering_id: str) -> None:
        term_id = db.scalar(select(SubjectOffering.term_id).where(SubjectOffering.id == offering_id))
        if term_id is None:
            raise ResourceNotFoundError("SubjectOffering", offering_id)
        AcademicService._lock_term(db, term_id, exclusive=False)
        if db.scalar(select(Term.is_active).where(Term.id == term_id)) is not True:
            raise BusinessRuleViolationError(
                message="Attendance changes require an open semester.",
                reason_code="TERM_CLOSED",
            )

    @staticmethod
    def update_term(
        db: Session, term_id: str, data: TermUpdate, actor: User, correlation_id: str,
    ) -> Term:
        if actor.role != UserRole.SUPER_ADMIN:
            raise PermissionDeniedError(message="Only a super admin may edit a semester.")
        AcademicService._lock_term(db, term_id, exclusive=True)
        term = db.get(Term, term_id, populate_existing=True)
        if not term:
            raise ResourceNotFoundError(resource="Term", identifier=term_id)
        start_date = data.start_date or term.start_date
        end_date = data.end_date or term.end_date
        if start_date > end_date:
            raise BusinessRuleViolationError(
                message="The semester end date must be on or after its start date.",
                reason_code="INVALID_TERM_DATES",
            )
        if data.is_active is not None and data.is_active != term.is_active:
            reason = (data.status_reason or "").strip()
            if len(reason) < 5:
                raise BusinessRuleViolationError(
                    message="A reason is required to close or reopen a semester.",
                    reason_code="TERM_STATUS_REASON_REQUIRED",
                )
            db.add(AuditEvent(
                actor_id=actor.id,
                action=AuditAction.TERM_STATUS_CHANGED,
                reason=reason,
                before_state={"term_id": term.id, "is_active": term.is_active},
                after_state={"term_id": term.id, "is_active": data.is_active},
                correlation_id=correlation_id,
            ))
            term.is_active = data.is_active
        term.term_type = data.term_type or term.term_type
        term.start_date = start_date
        term.end_date = end_date
        db.flush()
        return term

    @staticmethod
    def update_subject(db: Session, subject_id: str, data: SubjectUpdate, user: Optional[User] = None) -> Subject:
        subject = db.get(Subject, subject_id)
        if not subject:
            raise ResourceNotFoundError(resource="Subject", identifier=subject_id)
        if user and user.role == UserRole.ADMIN:
            if not user.department_id or subject.department_id != user.department_id:
                raise PermissionDeniedError(
                    message="Access denied: Department administrator cannot update subjects in another department.",
                    reason_code="DEPARTMENT_ACCESS_RESTRICTED",
                )
        if data.code is not None:
            subject.code = data.code.upper()
        if data.name is not None:
            subject.name = data.name
        if data.credits is not None:
            subject.credits = data.credits
        db.flush()
        return subject

    @staticmethod
    def update_offering(db: Session, offering_id: str, data: SubjectOfferingUpdate, user: Optional[User] = None) -> SubjectOffering:
        offering = db.get(SubjectOffering, offering_id)
        if not offering:
            raise ResourceNotFoundError(resource="SubjectOffering", identifier=offering_id)
        if user and user.role == UserRole.ADMIN:
            subject = db.get(Subject, offering.subject_id)
            if not subject or not user.department_id or subject.department_id != user.department_id:
                raise PermissionDeniedError(
                    message="Access denied: Department administrator cannot update offerings in another department.",
                    reason_code="DEPARTMENT_ACCESS_RESTRICTED",
                )
        if data.section is not None:
            offering.section = data.section
        if data.is_active is not None:
            offering.is_active = data.is_active
        db.flush()
        return offering

    @staticmethod
    def update_student_lifecycle(
        db: Session,
        student_id: str,
        status: StudentLifecycleStatus,
        reason: str,
        user: User,
        correlation_id: str,
    ) -> Student:
        student = db.get(Student, student_id)
        if not student:
            raise ResourceNotFoundError(resource="Student", identifier=student_id)
        cohort = db.get(Cohort, student.cohort_id)
        if user.role == UserRole.ADMIN:
            if not user.department_id or not cohort or cohort.department_id != user.department_id:
                raise PermissionDeniedError(
                    message="Access denied: Department administrator cannot update student lifecycle in another department.",
                    reason_code="DEPARTMENT_ACCESS_RESTRICTED",
                )
        prev_status = student.lifecycle_status.value if hasattr(student.lifecycle_status, "value") else str(student.lifecycle_status)
        new_status = status.value if hasattr(status, "value") else str(status)

        student.lifecycle_status = status
        student.is_active = (status == StudentLifecycleStatus.ACTIVE)

        if status in (StudentLifecycleStatus.GRADUATED, StudentLifecycleStatus.WITHDRAWN):
            # Biometric privacy & retention compliance (PRIV-18, Section 4.1):
            # Deactivate profiles and physically purge enrollment portraits
            from app.services.governance_service import GovernanceService
            from app.worker.adapters.recognizer_adapter import RecognizerAdapter
            db.execute(
                delete(EnrollmentProfile).where(EnrollmentProfile.student_id == student.id)
            )
            RecognizerAdapter.invalidate_gallery_cache()
            subs = list(db.execute(select(EnrollmentSubmission).where(EnrollmentSubmission.roll_number == student.roll_number)).scalars().all())
            for s in subs:
                GovernanceService.queue_portrait_deletion(db, s, student, user)
                s.status = EnrollmentSubmissionStatus.WITHDRAWN
                s.consent_acknowledged = False
                s.rejection_reason = f"Student transitioned to {new_status}; biometric enrollment withdrawn and portrait deletion requested."

        audit = AuditEvent(
            session_id=None,
            actor_id=user.id,
            action=AuditAction.STUDENT_LIFECYCLE_UPDATED,
            reason=reason,
            before_state={"student_id": student.id, "roll_number": student.roll_number, "lifecycle_status": prev_status},
            after_state={"student_id": student.id, "roll_number": student.roll_number, "lifecycle_status": new_status},
            correlation_id=correlation_id,
        )
        db.add(audit)
        db.flush()
        return student

    @staticmethod
    def rollover_cohort(
        db: Session,
        from_cohort_id: str,
        to_cohort_id: str,
        reason: str,
        user: User,
        correlation_id: str,
    ) -> dict:
        from_cohort = db.get(Cohort, from_cohort_id)
        if not from_cohort:
            raise ResourceNotFoundError(resource="Cohort", identifier=from_cohort_id)
        to_cohort = db.get(Cohort, to_cohort_id)
        if not to_cohort:
            raise ResourceNotFoundError(resource="Cohort", identifier=to_cohort_id)

        if user.role == UserRole.ADMIN:
            if (
                not user.department_id
                or from_cohort.department_id != user.department_id
                or to_cohort.department_id != user.department_id
            ):
                raise PermissionDeniedError(
                    message="Access denied: Department administrator cannot perform rollover across department boundaries.",
                    reason_code="DEPARTMENT_ACCESS_RESTRICTED",
                )

        students_stmt = select(Student).where(
            and_(
                Student.cohort_id == from_cohort_id,
                Student.lifecycle_status == StudentLifecycleStatus.ACTIVE,
            )
        )
        students = list(db.execute(students_stmt).scalars().all())

        for s in students:
            s.cohort_id = to_cohort_id

        audit = AuditEvent(
            session_id=None,
            actor_id=user.id,
            action=AuditAction.COHORT_ROLLOVER_EXECUTED,
            reason=reason,
            before_state={"from_cohort_id": from_cohort_id, "student_count": len(students)},
            after_state={"to_cohort_id": to_cohort_id, "promoted_count": len(students)},
            correlation_id=correlation_id,
        )
        db.add(audit)
        db.flush()
        return {
            "from_cohort_id": from_cohort_id,
            "to_cohort_id": to_cohort_id,
            "promoted_count": len(students),
            "timestamp": datetime.now(timezone.utc),
        }

    @staticmethod
    def update_student(
        db: Session,
        student_id: str,
        data: StudentUpdate,
        user: User,
        correlation_id: str,
    ) -> Student:
        """
        Privileged institutional permission to update student names, roll numbers, emails,
        and database details. Restricted strictly to DEVELOPER / SUPER_ADMIN roles.
        """
        if user.role not in (UserRole.DEVELOPER, UserRole.SUPER_ADMIN):
            raise PermissionDeniedError(
                message="Student database modifications require DEVELOPER or SUPER_ADMIN role.",
                reason_code="DEVELOPER_PRIVILEGE_REQUIRED",
            )

        student = db.get(Student, student_id)
        if not student:
            student = db.execute(select(Student).where(Student.roll_number == student_id)).scalar_one_or_none()
        if not student:
            raise ResourceNotFoundError(resource="Student", identifier=student_id)

        before_state = {
            "full_name": student.full_name,
            "roll_number": student.roll_number,
            "institutional_email": student.institutional_email,
            "cohort_id": student.cohort_id,
            "lifecycle_status": student.lifecycle_status.value if hasattr(student.lifecycle_status, "value") else str(student.lifecycle_status),
            "is_active": student.is_active,
        }

        old_roll = student.roll_number

        if data.full_name is not None and data.full_name.strip():
            student.full_name = data.full_name.strip()
        if data.roll_number is not None and data.roll_number.strip():
            student.roll_number = data.roll_number.strip()
        if data.institutional_email is not None:
            student.institutional_email = data.institutional_email.strip() or None
        if data.cohort_id is not None and data.cohort_id.strip():
            student.cohort_id = data.cohort_id.strip()
        if data.lifecycle_status is not None:
            student.lifecycle_status = data.lifecycle_status
        if data.is_active is not None:
            student.is_active = data.is_active

        # If department_code or academic_year is provided, resolve department & assign matching cohort
        target_dept = data.department_code.strip().upper() if data.department_code else None
        target_year = data.academic_year.strip() if data.academic_year else None

        if target_dept or target_year:
            from app.services.sync_service import SyncService
            eff_dept = target_dept or (
                student.cohort.department.code
                if student.cohort and student.cohort.department
                else "ALL"
            )
            matching_cohort = SyncService._resolve_target_cohort(
                db,
                user=user,
                department_code=eff_dept,
                academic_year=target_year,
                roll_number=student.roll_number,
            )
            if matching_cohort:
                student.cohort_id = matching_cohort.id

        # Keep matching enrollment submissions in sync if roll number, name, dept, or year was rewritten
        subs = list(db.execute(select(EnrollmentSubmission).where(EnrollmentSubmission.roll_number == old_roll)).scalars().all())
        for s in subs:
            s.roll_number = student.roll_number
            s.full_name = student.full_name
            if student.institutional_email:
                s.institutional_email = student.institutional_email
            if target_dept:
                s.department = target_dept
            if target_year:
                s.academic_year = target_year

        after_state = {
            "full_name": student.full_name,
            "roll_number": student.roll_number,
            "institutional_email": student.institutional_email,
            "cohort_id": student.cohort_id,
            "lifecycle_status": student.lifecycle_status.value if hasattr(student.lifecycle_status, "value") else str(student.lifecycle_status),
            "is_active": student.is_active,
        }

        student.updated_at = datetime.now(timezone.utc)
        audit = AuditEvent(
            session_id=None,
            actor_id=user.id,
            action=AuditAction.DEVELOPER_STUDENT_MODIFIED,
            reason=f"Developer {user.email} rewrote student record {student.roll_number}",
            before_state=before_state,
            after_state=after_state,
            correlation_id=correlation_id,
        )
        db.add(audit)
        AcademicService._emit_directory_sync_event(db, student.cohort.department_id if student.cohort else None)
        db.commit()
        db.refresh(student)
        return student

    @staticmethod
    def delete_student_photo(
        db: Session,
        student_id: str,
        user: User,
        correlation_id: str,
    ) -> dict:
        """
        Deletes all biometric face embeddings and portraits from the database for a student.
        Restricted strictly to DEVELOPER / SUPER_ADMIN roles.
        """
        if user.role not in (UserRole.DEVELOPER, UserRole.SUPER_ADMIN):
            raise PermissionDeniedError(
                message="Deleting student biometric photos requires DEVELOPER or SUPER_ADMIN role.",
                reason_code="DEVELOPER_PRIVILEGE_REQUIRED",
            )

        student = db.get(Student, student_id)
        if not student:
            student = db.execute(select(Student).where(Student.roll_number == student_id)).scalar_one_or_none()
        if not student:
            raise ResourceNotFoundError(resource="Student", identifier=student_id)

        # 1. Delete all EnrollmentProfile vectors across all namespaces
        from app.worker.adapters.recognizer_adapter import RecognizerAdapter
        profiles_deleted = db.execute(
            delete(EnrollmentProfile).where(EnrollmentProfile.student_id == student.id)
        ).rowcount
        RecognizerAdapter.invalidate_gallery_cache()

        # 2. Update matching EnrollmentSubmission records: physically delete storage asset & mark RECAPTURE_REQUIRED
        from app.services.governance_service import GovernanceService
        subs = list(db.execute(select(EnrollmentSubmission).where(EnrollmentSubmission.roll_number == student.roll_number)).scalars().all())
        submissions_updated = 0
        for s in subs:
            GovernanceService.queue_portrait_deletion(db, s, student, user)
            s.status = EnrollmentSubmissionStatus.RECAPTURE_REQUIRED
            s.rejection_reason = "Biometric photograph deletion requested by developer."
            submissions_updated += 1

        student.updated_at = datetime.now(timezone.utc)
        audit = AuditEvent(
            session_id=None,
            actor_id=user.id,
            action=AuditAction.DEVELOPER_PHOTO_DELETED,
            reason=f"Developer {user.email} requested portrait deletion and removed profiles for student {student.roll_number}",
            before_state={"student_id": student.id, "roll_number": student.roll_number},
            after_state={"profiles_deleted": profiles_deleted, "submissions_updated": submissions_updated},
            correlation_id=correlation_id,
        )
        db.add(audit)
        AcademicService._emit_directory_sync_event(db, student.cohort.department_id if student.cohort else None)
        db.commit()

        return {
            "success": True,
            "student_id": student.id,
            "roll_number": student.roll_number,
            "profiles_deleted": profiles_deleted,
            "submissions_updated": submissions_updated,
            "message": f"Portrait deletion requested; {profiles_deleted} face embedding profile(s) removed.",
        }

    @staticmethod
    def update_student_photo(
        db: Session,
        student_id: str,
        file_bytes: bytes,
        user: User,
        correlation_id: str,
    ) -> dict:
        """
        Privileged permission to upload/replace a student's portrait photo
        and recompute embeddings for Option 1, Option 3, and Fine-Tuned models.
        Restricted strictly to DEVELOPER / SUPER_ADMIN roles.
        """
        if user.role not in (UserRole.DEVELOPER, UserRole.SUPER_ADMIN):
            raise PermissionDeniedError(
                message="Updating student photos requires DEVELOPER or SUPER_ADMIN role.",
                reason_code="DEVELOPER_PRIVILEGE_REQUIRED",
            )

        student = db.get(Student, student_id)
        if not student:
            student = db.execute(select(Student).where(Student.roll_number == student_id)).scalar_one_or_none()
        if not student:
            raise ResourceNotFoundError(resource="Student", identifier=student_id)

        dept_code = "CSE"
        if student.cohort and student.cohort.department:
            dept_code = student.cohort.department.code
        else:
            sub = db.execute(select(EnrollmentSubmission).where(EnrollmentSubmission.roll_number == student.roll_number)).scalars().first()
            if sub and sub.department:
                dept_code = sub.department

        year = "2023-2027"
        if student.cohort:
            adm = getattr(student.cohort, "admission_year", None)
            grad = getattr(student.cohort, "graduation_year", None)
            if adm and grad:
                year = f"{adm}-{grad}"
            elif hasattr(student.cohort, "academic_year") and student.cohort.academic_year:
                year = str(student.cohort.academic_year)
        else:
            sub = db.execute(select(EnrollmentSubmission).where(EnrollmentSubmission.roll_number == student.roll_number)).scalars().first()
            if sub and sub.academic_year:
                year = sub.academic_year

        from app.services.enrollment_service import EnrollmentService
        res = EnrollmentService.direct_enroll_student(
            db=db,
            roll_number=student.roll_number,
            full_name=student.full_name,
            department=dept_code,
            academic_year=year,
            institutional_email=student.institutional_email,
            cohort_id=student.cohort_id,
            file_bytes=file_bytes,
            actor_id=user.id,
        )

        student.updated_at = datetime.now(timezone.utc)
        audit = AuditEvent(
            session_id=None,
            actor_id=user.id,
            action=AuditAction.DEVELOPER_STUDENT_MODIFIED,
            reason=f"Developer {user.email} changed portrait photo for student {student.roll_number}",
            before_state={"student_id": student.id, "roll_number": student.roll_number},
            after_state={"cloudinary_photo_url": res.get("cloudinary_photo_url"), "models_enrolled": res.get("models_enrolled")},
            correlation_id=correlation_id,
        )
        db.add(audit)
        AcademicService._emit_directory_sync_event(db, student.cohort.department_id if student.cohort else None)
        db.commit()

        return res

    @staticmethod
    def delete_student(
        db: Session,
        student_id: str,
        user: User,
        correlation_id: str,
    ) -> dict:
        """
        Deletes an unused student record. Students with recorded activity require lifecycle withdrawal.
        Restricted strictly to DEVELOPER / SUPER_ADMIN roles.
        """
        if user.role not in (UserRole.DEVELOPER, UserRole.SUPER_ADMIN):
            raise PermissionDeniedError(
                message="Deleting student records requires DEVELOPER or SUPER_ADMIN role.",
                reason_code="DEVELOPER_PRIVILEGE_REQUIRED",
            )

        student = db.scalar(select(Student).where(Student.id == student_id).with_for_update())
        if student is None:
            student = db.scalar(select(Student).where(Student.roll_number == student_id).with_for_update())
        if student is None:
            raise ResourceNotFoundError(resource="Student", identifier=student_id)

        from app.domain.models.attendance import AttendanceAppeal, AttendanceRecord
        from app.domain.models.capture import FaceEvidence
        from app.domain.models.session import SnapshotStudentItem
        from app.domain.models.student import BiometricDeletionRecord, StudentDataCorrection

        roll, name, sid = student.roll_number, student.full_name, student.id
        # A hard delete is only meaningful for an unused student record.
        # Preserve signed receipts, frozen rosters, consent and pending deletion locators.
        associations = (
            SnapshotStudentItem.student_id == sid, AttendanceRecord.student_id == sid,
            AttendanceAppeal.student_id == sid, Enrollment.student_id == sid,
            FaceEvidence.candidate_student_id == sid, StudentDataCorrection.student_id == sid,
            BiometricConsentRevision.student_id == sid, BiometricDeletionRecord.student_id == sid,
            EnrollmentProfile.student_id == sid, EnrollmentSubmission.roll_number == roll,
            User.student_id == sid,
        )
        if db.scalar(select(or_(*(select(1).where(condition).exists() for condition in associations)))):
            raise BusinessRuleViolationError(
                message="This student has academic or biometric history. Use lifecycle withdrawal to retain the ledger and request biometric erasure.",
                reason_code="STUDENT_HISTORY_REQUIRES_WITHDRAWAL",
            )
        dept_id = student.cohort.department_id if student.cohort else None
        if db.execute(delete(Student).where(Student.id == sid)).rowcount != 1:
            raise PermissionDeniedError(message="Student deletion is outside the authorized scope.")

        audit = AuditEvent(
            session_id=None,
            actor_id=user.id,
            action=AuditAction.DEVELOPER_STUDENT_MODIFIED,
            reason=f"Developer {user.email} deleted student {roll} ({name}) completely from database",
            before_state={"student_id": student_id, "roll_number": roll, "full_name": name},
            after_state={"deleted": True},
            correlation_id=correlation_id,
        )
        db.add(audit)
        AcademicService._emit_directory_sync_event(db, dept_id)
        db.commit()

        return {
            "success": True,
            "roll_number": roll,
            "full_name": name,
            "message": f"Student {name} ({roll}) deleted permanently from the database.",
        }

    @staticmethod
    def _emit_directory_sync_event(db: Session, department_id: Optional[str]) -> None:
        from app.schemas.events import EventMessage, RealtimeEventType
        from app.services.event_broadcaster import broadcaster
        ts = datetime.now(timezone.utc).isoformat()
        channels = ["global:sync"]
        if department_id:
            channels.append(f"department:{department_id}")
        for ch in channels:
            broadcaster._write_outbox(
                EventMessage(
                    event_type=RealtimeEventType.STUDENT_DIRECTORY_SYNC_REQUIRED,
                    channel=ch,
                    payload={"scope": "students", "updated_at": ts},
                ),
                db,
            )
        if db.get_bind().dialect.name != "postgresql":
            broadcaster.dispatch_pending_outbox_events(db)

    # =========================================================================
    # Timetable, Substitutions & Rescheduled/Cancelled Exceptions
    # =========================================================================

    @staticmethod
    def _validate_timetable_slot(db: Session, slot: TimetableSlot, offering: SubjectOffering) -> None:
        try:
            start, end = (time.fromisoformat(value) for value in (slot.start_time, slot.end_time))
            if any(value.tzinfo or value.second or value.microsecond for value in (start, end)) or start >= end:
                raise ValueError
        except ValueError:
            raise BusinessRuleViolationError(
                message="Enter a start and end time in HH:MM order.",
                reason_code="INVALID_TIMETABLE_INTERVAL",
            ) from None
        slot.start_time, slot.end_time = (value.isoformat(timespec="minutes") for value in (start, end))
        slot.room_code = slot.room_code.strip()
        if not slot.room_code:
            raise BusinessRuleViolationError(message="A classroom is required.", reason_code="INVALID_TIMETABLE_ROOM")
        if not slot.is_active:
            return

        if slot.class_group_id:
            group = db.get(AuthorizedClassGroup, slot.class_group_id)
            if group is None or group.offering_id != offering.id:
                raise BusinessRuleViolationError(
                    message="The joint class group must belong to the offering.",
                    reason_code="CLASS_GROUP_MISMATCH",
                )
    @staticmethod
    def _save_schedule_change(db: Session, row, slot_id: Optional[str], source_day: Optional[date] = None):
        from app.services.schedule_conflicts_v1 import occupancy_conflict_query

        message = "This time overlaps a timetable slot for the faculty, classroom, or cohort."
        db.add(row)
        try:
            db.flush()
            if db.get_bind().dialect.name == "sqlite":
                target = row.id if isinstance(row, TimetableSlot) else slot_id
                conflict = db.scalar(text(occupancy_conflict_query(False)), {
                    "offering_id": row.offering_id, "slot_id": target, "source_day": source_day.isoformat() if source_day else None,
                })
                if conflict:
                    db.rollback()
                    raise BusinessRuleViolationError(message, "TIMETABLE_CONFLICT")
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            if getattr(getattr(exc.orig, "diag", None), "constraint_name", "") == "k2_timetable_occupancy":
                raise BusinessRuleViolationError(message, "TIMETABLE_CONFLICT") from None
            raise
        db.refresh(row)
        return row

    @staticmethod
    def create_timetable_slot(
        db: Session,
        data: TimetableSlotCreate,
        user: User,
    ) -> TimetableSlot:
        if db.bind and db.bind.dialect.name == "postgresql":
            db.execute(text("SELECT pg_advisory_xact_lock(16308, 1)"))
        offering = db.get(SubjectOffering, data.offering_id)
        if not offering:
            raise ResourceNotFoundError("SubjectOffering", data.offering_id)
        subject = db.get(Subject, offering.subject_id)
        if user.role == UserRole.ADMIN and (not subject or user.department_id != subject.department_id):
            raise PermissionDeniedError(
                message="Department administrators may only manage timetable slots within their assigned department.",
                reason_code="DEPARTMENT_ACCESS_RESTRICTED",
            )
        slot = TimetableSlot(
            offering_id=data.offering_id,
            class_group_id=data.class_group_id,
            faculty_id=data.faculty_id,
            day_of_week=data.day_of_week,
            start_time=data.start_time,
            end_time=data.end_time,
            room_code=data.room_code,
            is_active=True,
        )
        AcademicService._validate_timetable_slot(db, slot, offering)
        return AcademicService._save_schedule_change(db, slot, slot.id)

    @staticmethod
    def list_timetable_slots(
        db: Session,
        user: User,
        offering_id: Optional[str] = None,
    ) -> List[TimetableSlot]:
        stmt = select(TimetableSlot).order_by(TimetableSlot.day_of_week, TimetableSlot.start_time)
        if offering_id:
            stmt = stmt.where(TimetableSlot.offering_id == offering_id)
        if user.role == UserRole.ADMIN:
            stmt = stmt.join(SubjectOffering, TimetableSlot.offering_id == SubjectOffering.id).join(
                Subject, SubjectOffering.subject_id == Subject.id
            ).where(Subject.department_id == user.department_id)
        elif user.role in (UserRole.FACULTY, UserRole.SUB_ADMIN):
            fac = db.execute(select(Faculty).where(Faculty.user_id == user.id)).scalar_one_or_none()
            if not fac:
                return []
            stmt = stmt.where(TimetableSlot.faculty_id == fac.id)
        return list(db.execute(stmt).scalars().all())

    @staticmethod
    def update_timetable_slot(
        db: Session,
        slot_id: str,
        data: TimetableSlotUpdate,
        user: User,
    ) -> TimetableSlot:
        if db.bind and db.bind.dialect.name == "postgresql":
            db.execute(text("SELECT pg_advisory_xact_lock(16308, 1)"))
        slot = db.get(TimetableSlot, slot_id)
        if not slot:
            raise ResourceNotFoundError("TimetableSlot", slot_id)
        offering = db.get(SubjectOffering, slot.offering_id)
        subject = db.get(Subject, offering.subject_id) if offering else None
        if user.role == UserRole.ADMIN and (not subject or user.department_id != subject.department_id):
            raise PermissionDeniedError(
                message="Department administrators may only update timetable slots within their assigned department.",
                reason_code="DEPARTMENT_ACCESS_RESTRICTED",
            )
        if data.day_of_week is not None:
            slot.day_of_week = data.day_of_week
        if data.start_time is not None:
            slot.start_time = data.start_time
        if data.end_time is not None:
            slot.end_time = data.end_time
        if data.room_code is not None:
            slot.room_code = data.room_code
        if data.is_active is not None:
            slot.is_active = data.is_active
        if offering is None:
            raise ResourceNotFoundError("SubjectOffering", slot.offering_id)
        with db.no_autoflush:
            AcademicService._validate_timetable_slot(db, slot, offering)
        return AcademicService._save_schedule_change(db, slot, slot.id)

    @staticmethod
    def create_faculty_substitution(
        db: Session,
        data: FacultySubstitutionCreate,
        user: User,
    ) -> FacultySubstitution:
        offering = db.get(SubjectOffering, data.offering_id)
        if not offering:
            raise ResourceNotFoundError("SubjectOffering", data.offering_id)
        subject = db.get(Subject, offering.subject_id)
        if user.role == UserRole.ADMIN and (not subject or user.department_id != subject.department_id):
            raise PermissionDeniedError(
                message="Department administrators may only authorize substitutions within their assigned department.",
                reason_code="DEPARTMENT_ACCESS_RESTRICTED",
            )
        if data.original_faculty_id == data.substitute_faculty_id:
            raise BusinessRuleViolationError(
                message="Substitute faculty must differ from original faculty.",
                reason_code="INVALID_SUBSTITUTION",
            )
        if data.slot_id:
            slot = db.get(TimetableSlot, data.slot_id)
            if not slot or not slot.is_active or slot.offering_id != offering.id or slot.faculty_id != data.original_faculty_id:
                raise BusinessRuleViolationError(
                    message="The active timetable slot must belong to the offering and original faculty.",
                    reason_code="SUBSTITUTION_SLOT_MISMATCH",
                )
        sub = FacultySubstitution(
            offering_id=data.offering_id,
            slot_id=data.slot_id,
            original_faculty_id=data.original_faculty_id,
            substitute_faculty_id=data.substitute_faculty_id,
            substitution_date=data.substitution_date,
            reason=data.reason,
            status="APPROVED",
            approved_by_user_id=user.id,
        )
        return AcademicService._save_schedule_change(db, sub, data.slot_id, data.substitution_date)

    @staticmethod
    def list_faculty_substitutions(
        db: Session,
        user: User,
        offering_id: Optional[str] = None,
    ) -> List[FacultySubstitution]:
        stmt = select(FacultySubstitution).order_by(FacultySubstitution.substitution_date.desc())
        if offering_id:
            stmt = stmt.where(FacultySubstitution.offering_id == offering_id)
        if user.role == UserRole.ADMIN:
            stmt = stmt.join(SubjectOffering, FacultySubstitution.offering_id == SubjectOffering.id).join(
                Subject, SubjectOffering.subject_id == Subject.id
            ).where(Subject.department_id == user.department_id)
        elif user.role in (UserRole.FACULTY, UserRole.SUB_ADMIN):
            own_id = select(Faculty.id).where(Faculty.user_id == user.id).scalar_subquery()
            stmt = stmt.where(
                (FacultySubstitution.original_faculty_id == own_id)
                | (FacultySubstitution.substitute_faculty_id == own_id)
            )
        return list(db.execute(stmt).scalars().all())

    @staticmethod
    def create_timetable_exception(
        db: Session,
        data: TimetableExceptionCreate,
        user: User,
    ) -> TimetableException:
        offering = db.get(SubjectOffering, data.offering_id)
        if not offering:
            raise ResourceNotFoundError("SubjectOffering", data.offering_id)
        subject = db.get(Subject, offering.subject_id)
        if user.role == UserRole.ADMIN and (not subject or user.department_id != subject.department_id):
            raise PermissionDeniedError(
                message="Department administrators may only manage timetable exceptions within their assigned department.",
                reason_code="DEPARTMENT_ACCESS_RESTRICTED",
            )
        if data.slot_id:
            slot = db.get(TimetableSlot, data.slot_id)
            if not slot or not slot.is_active or slot.offering_id != offering.id:
                raise BusinessRuleViolationError(
                    message="The active timetable slot must belong to the offering.",
                    reason_code="EXCEPTION_SLOT_MISMATCH",
                )
        if data.exception_type == "RESCHEDULED":
            try:
                start = time.fromisoformat(data.rescheduled_start_time or "")
                end = time.fromisoformat(data.rescheduled_end_time or "")
                if (not data.rescheduled_date or not (data.rescheduled_room_code or "").strip()
                        or any(value.tzinfo or value.second or value.microsecond for value in (start, end))
                        or start >= end):
                    raise ValueError
            except ValueError:
                raise BusinessRuleViolationError(
                    message="A replacement date, classroom and valid start/end times are required.",
                    reason_code="INVALID_REPLACEMENT_SCHEDULE",
                ) from None
            data = data.model_copy(update={
                "rescheduled_start_time": start.isoformat(timespec="minutes"),
                "rescheduled_end_time": end.isoformat(timespec="minutes"),
                "rescheduled_room_code": data.rescheduled_room_code.strip(),
            })
        exc = TimetableException(
            offering_id=data.offering_id,
            slot_id=data.slot_id,
            exception_date=data.exception_date,
            exception_type=data.exception_type,
            rescheduled_date=data.rescheduled_date,
            rescheduled_start_time=data.rescheduled_start_time,
            rescheduled_end_time=data.rescheduled_end_time,
            rescheduled_room_code=data.rescheduled_room_code,
            reason=data.reason,
            created_by_user_id=user.id,
        )
        return AcademicService._save_schedule_change(db, exc, data.slot_id, data.exception_date)

    @staticmethod
    def list_timetable_exceptions(
        db: Session,
        user: User,
        offering_id: Optional[str] = None,
    ) -> List[TimetableException]:
        stmt = select(TimetableException).order_by(TimetableException.exception_date.desc())
        if offering_id:
            stmt = stmt.where(TimetableException.offering_id == offering_id)
        if user.role == UserRole.ADMIN:
            stmt = stmt.join(SubjectOffering, TimetableException.offering_id == SubjectOffering.id).join(
                Subject, SubjectOffering.subject_id == Subject.id
            ).where(Subject.department_id == user.department_id)
        elif user.role in (UserRole.FACULTY, UserRole.SUB_ADMIN):
            own_id = select(Faculty.id).where(Faculty.user_id == user.id).scalar_subquery()
            exc = TimetableException
            own_slot = select(TimetableSlot.id).where(
                TimetableSlot.faculty_id == own_id,
                TimetableSlot.offering_id == exc.offering_id,
                exc.slot_id.is_(None) | (TimetableSlot.id == exc.slot_id),
            ).exists()
            assigned = select(FacultyAssignment.id).where(
                FacultyAssignment.offering_id == exc.offering_id,
                FacultyAssignment.faculty_id == own_id,
                FacultyAssignment.is_active.is_(True),
                exc.exception_date.between(FacultyAssignment.start_date, FacultyAssignment.end_date),
                exc.slot_id.is_(None),
            ).exists()
            covering = select(FacultySubstitution.id).where(
                FacultySubstitution.offering_id == exc.offering_id,
                FacultySubstitution.substitute_faculty_id == own_id,
                FacultySubstitution.status == "APPROVED",
                FacultySubstitution.substitution_date == exc.exception_date,
                exc.slot_id.is_(None) | (FacultySubstitution.slot_id == exc.slot_id),
            ).exists()
            stmt = stmt.where(own_slot | assigned | covering)
        return list(db.execute(stmt).scalars().all())

    @staticmethod
    def get_faculty_schedule(
        db: Session,
        faculty_id: str,
        start_date: Optional[date] = None,
        days: int = 7,
    ) -> List[FacultyScheduleEntry]:
        anchor = start_date or settings.campus_today()
        end_window = anchor + timedelta(days=max(0, days - 1))

        own_slots = list(
            db.execute(
                select(TimetableSlot).where(
                    TimetableSlot.faculty_id == faculty_id,
                    TimetableSlot.is_active == True,
                )
            ).scalars().all()
        )
        subs_in = list(
            db.execute(
                select(FacultySubstitution).where(
                    FacultySubstitution.substitute_faculty_id == faculty_id,
                    FacultySubstitution.substitution_date >= anchor,
                    FacultySubstitution.substitution_date <= end_window,
                    FacultySubstitution.status == "APPROVED",
                )
            ).scalars().all()
        )
        subs_out = list(
            db.execute(
                select(FacultySubstitution).where(
                    FacultySubstitution.original_faculty_id == faculty_id,
                    FacultySubstitution.substitution_date >= anchor,
                    FacultySubstitution.substitution_date <= end_window,
                    FacultySubstitution.status == "APPROVED",
                )
            ).scalars().all()
        )

        offering_ids = {s.offering_id for s in own_slots} | {s.offering_id for s in subs_in}
        if not offering_ids:
            return []

        offerings = {
            o.id: o
            for o in db.execute(select(SubjectOffering).where(SubjectOffering.id.in_(offering_ids))).scalars().all()
        }
        subjects = {
            sub.id: sub
            for sub in db.execute(
                select(Subject).where(Subject.id.in_([o.subject_id for o in offerings.values()]))
            ).scalars().all()
        }
        exceptions = list(
            db.execute(
                select(TimetableException).where(
                    TimetableException.offering_id.in_(offering_ids),
                    or_(
                        TimetableException.exception_date.between(anchor, end_window),
                        TimetableException.rescheduled_date.between(anchor, end_window),
                    ),
                )
            ).scalars().all()
        )
        exc_by_key = {(e.offering_id, e.exception_date, e.slot_id): e for e in exceptions}
        sub_out_by_key = {(s.offering_id, s.substitution_date, s.slot_id): s for s in subs_out}

        entries: List[FacultyScheduleEntry] = []
        dates = {anchor + timedelta(days=offset) for offset in range(max(1, days))}
        dates.update(exc.exception_date for exc in exceptions if exc.rescheduled_date)
        for cur_date in sorted(dates):
            dow = cur_date.weekday()
            for slot in own_slots:
                if slot.day_of_week != dow:
                    continue
                off = offerings.get(slot.offering_id)
                sub = subjects.get(off.subject_id) if off else None
                if not off or not sub:
                    continue
                exc = exc_by_key.get((off.id, cur_date, slot.id)) or exc_by_key.get((off.id, cur_date, None))
                sub_out = sub_out_by_key.get((off.id, cur_date, slot.id)) or sub_out_by_key.get((off.id, cur_date, None))
                status_label = "SCHEDULED"
                sched_date = cur_date
                start_t = slot.start_time
                end_t = slot.end_time
                room = slot.room_code
                notes = None
                if exc:
                    status_label = exc.exception_type
                    notes = exc.reason
                    if exc.exception_type == "RESCHEDULED":
                        sched_date = exc.rescheduled_date or cur_date
                        start_t = exc.rescheduled_start_time or start_t
                        end_t = exc.rescheduled_end_time or end_t
                        room = exc.rescheduled_room_code or room
                elif sub_out:
                    status_label = "SUBSTITUTED_OUT"
                    notes = sub_out.reason

                entries.append(
                    FacultyScheduleEntry(
                        slot_id=slot.id,
                        offering_id=off.id,
                        subject_code=sub.code,
                        subject_name=sub.name,
                        section=off.section,
                        scheduled_date=sched_date,
                        day_of_week=sched_date.weekday(),
                        start_time=start_t,
                        end_time=end_t,
                        room_code=room,
                        schedule_status=status_label,
                        notes=notes,
                    )
                )

            for s_in in subs_in:
                if s_in.substitution_date != cur_date:
                    continue
                off = offerings.get(s_in.offering_id)
                sub = subjects.get(off.subject_id) if off else None
                if not off or not sub:
                    continue
                ref_slot = db.get(TimetableSlot, s_in.slot_id) if s_in.slot_id else None
                entries.append(
                    FacultyScheduleEntry(
                        slot_id=s_in.slot_id,
                        offering_id=off.id,
                        subject_code=sub.code,
                        subject_name=sub.name,
                        section=off.section,
                        scheduled_date=cur_date,
                        day_of_week=dow,
                        start_time=ref_slot.start_time if ref_slot else "09:00",
                        end_time=ref_slot.end_time if ref_slot else "09:50",
                        room_code=ref_slot.room_code if ref_slot else "LH-101",
                        schedule_status="SUBSTITUTE_DUTY",
                        notes=s_in.reason,
                    )
                )

        entries = [entry for entry in entries if anchor <= entry.scheduled_date <= end_window]
        entries.sort(key=lambda e: (e.scheduled_date, e.start_time))
        return entries
