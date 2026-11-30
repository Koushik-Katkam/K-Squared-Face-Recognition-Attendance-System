"""
K² FRS — Academic Administration & Eligibility Service.
"""

from datetime import date, datetime, timezone, timedelta
import hashlib
import hmac
import json
from typing import List, Optional
from sqlalchemy import select, and_, delete, text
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
)
from app.domain.models.student import Student, Enrollment, EnrollmentProfile, EnrollmentSubmission
from app.domain.models.audit import AuditEvent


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
    StudentCreate,
    StudentUpdate,
    StudentLifecycleUpdate,
    CohortRolloverRequest,
    CohortRolloverResponse,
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
            today = utc_now().date()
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

        enrollments = db.query(Enrollment).filter(
            Enrollment.offering_id == offering_id,
            Enrollment.status == EnrollmentStatus.ACTIVE,
        ).all()

        student_ids = [e.student_id for e in enrollments]
        students = db.query(Student).filter(
            Student.id.in_(student_ids),
            Student.is_active == True,
        ).all() if student_ids else []

        now = utc_now()
        expires_at = now + timedelta(hours=24)

        students_data = []
        total_embeddings = 0
        for s in students:
            active_profiles = [p for p in s.profiles if p.is_active and p.vector_data]
            embeddings_map = {}
            for p in active_profiles:
                embeddings_map[p.embedding_namespace] = p.vector_data
                total_embeddings += 1

            students_data.append({
                "student_id": s.id,
                "roll_number": s.roll_number,
                "full_name": s.full_name,
                "department": dept.code if dept else (cohort.name.split("-")[0] if cohort else "GEN"),
                "academic_year": year_str,
                "section": offering.section,
                "portrait_base64": "",
                "embeddings": embeddings_map,
            })

        dept_code = dept.code if dept else "CSE"
        subj_code = subject.code if subject else "CS101"
        subj_name = subject.name if subject else "Subject"

        # 4. Complete canonical pack assembly & asymmetric ECDSA P-256 signature (NEW-32)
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
            "size_bytes": 1024 * len(students_data) + 512 * total_embeddings,
            "model_artifact_id": "face_recognition_sface_2021dec",
            "embedding_namespace": "sface_128d_v1",
            "consent_version": "DPDP_ACT_2023_V1",
            "issued_at": now.isoformat(),
            "expires_at": expires_at.isoformat(),
            "students": students_data,
        }

        canonical_bytes = canonical_pack_bytes(pack_payload)
        integrity_hmac = hmac.new(settings.SECRET_KEY.encode("utf-8"), canonical_bytes, hashlib.sha256).hexdigest()
        signature = sign_class_pack(pack_payload)

        # 5. Audit trail emission for biometric data export (Section 4.4)
        audit = AuditEvent(
            session_id=None,
            actor_id=user.id,
            action=AuditAction.CLASS_PACK_EXPORTED,
            reason=f"Class pack downloaded for offering {offering.id} ({subj_code}) by {user.role.value} {user.email}",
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
                action=AuditAction.CLASS_PACK_EXPORTED if hasattr(AuditAction, "ASSIGNMENT_UPDATED") is False else AuditAction.ASSIGNMENT_UPDATED,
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
    ) -> FacultyAssignment:
        """
        Server-side authorization invariant:
        Validates faculty is actively assigned to the offering/group on check_date.
        """
        target_date = check_date or date.today()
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
        assignment = result.scalar_one_or_none()
        if not assignment:
            raise PermissionDeniedError(
                message="Faculty member does not possess active, effective assignment for this academic offering.",
                reason_code="FACULTY_NOT_ASSIGNED",
            )
        return assignment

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
            today = date.today()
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
    def update_term(db: Session, term_id: str, data: TermUpdate) -> Term:
        term = db.get(Term, term_id)
        if not term:
            raise ResourceNotFoundError(resource="Term", identifier=term_id)
        if data.term_type is not None:
            term.term_type = data.term_type
        if data.start_date is not None:
            term.start_date = data.start_date
        if data.end_date is not None:
            term.end_date = data.end_date
        if data.is_active is not None:
            term.is_active = data.is_active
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
            db.execute(
                delete(EnrollmentProfile).where(EnrollmentProfile.student_id == student.id)
            )
            subs = list(db.execute(select(EnrollmentSubmission).where(EnrollmentSubmission.roll_number == student.roll_number)).scalars().all())
            for s in subs:
                old_path = s.photo_storage_path
                if old_path and not old_path.startswith("[CONFIRMED_PURGED"):
                    success = GovernanceService.execute_durable_biometric_deletion(
                        db=db,
                        student_id=student.id,
                        roll_number=student.roll_number,
                        target_type="ENROLLMENT_PORTRAIT",
                        target_id=s.id,
                        storage_path=old_path,
                        user_id=user.id,
                    )
                    if success:
                        s.photo_storage_path = f"[CONFIRMED_PURGED_LIFECYCLE_{new_status}_{utc_now().isoformat()}]"
                    else:
                        s.photo_storage_path = f"[PENDING_PURGE_RETRY_LIFECYCLE_{new_status}_{utc_now().isoformat()}]"
                s.status = EnrollmentSubmissionStatus.WITHDRAWN
                s.consent_acknowledged = False
                s.rejection_reason = f"Student transitioned to {new_status}; biometric enrollment purged."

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
            cohort_stmt = select(Cohort).join(Department, Cohort.department_id == Department.id)
            if target_dept:
                cohort_stmt = cohort_stmt.where(Department.code == target_dept)
            if target_year:
                cohort_stmt = cohort_stmt.where(Cohort.academic_year == target_year)
            matching_cohort = db.execute(cohort_stmt).scalars().first()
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
        profiles_deleted = db.execute(
            delete(EnrollmentProfile).where(EnrollmentProfile.student_id == student.id)
        ).rowcount

        # 2. Update matching EnrollmentSubmission records: physically delete storage asset & mark RECAPTURE_REQUIRED
        from app.services.governance_service import GovernanceService
        subs = list(db.execute(select(EnrollmentSubmission).where(EnrollmentSubmission.roll_number == student.roll_number)).scalars().all())
        submissions_updated = 0
        for s in subs:
            old_path = s.photo_storage_path
            if old_path and not old_path.startswith("[CONFIRMED_PURGED"):
                success = GovernanceService.execute_durable_biometric_deletion(
                    db=db,
                    student_id=student.id,
                    roll_number=student.roll_number,
                    target_type="ENROLLMENT_PORTRAIT",
                    target_id=s.id,
                    storage_path=old_path,
                    user_id=user.id,
                )
                if success:
                    s.photo_storage_path = f"[CONFIRMED_PURGED_{utc_now().isoformat()}]"
                else:
                    s.photo_storage_path = f"[PENDING_PURGE_RETRY_{utc_now().isoformat()}]"
            s.status = EnrollmentSubmissionStatus.RECAPTURE_REQUIRED
            s.rejection_reason = "Biometric photograph purged by Developer request."
            submissions_updated += 1

        audit = AuditEvent(
            session_id=None,
            actor_id=user.id,
            action=AuditAction.DEVELOPER_PHOTO_DELETED,
            reason=f"Developer {user.email} purged biometric photo and profiles for student {student.roll_number}",
            before_state={"student_id": student.id, "roll_number": student.roll_number},
            after_state={"profiles_deleted": profiles_deleted, "submissions_updated": submissions_updated},
            correlation_id=correlation_id,
        )
        db.add(audit)
        db.commit()

        return {
            "success": True,
            "student_id": student.id,
            "roll_number": student.roll_number,
            "profiles_deleted": profiles_deleted,
            "submissions_updated": submissions_updated,
            "message": f"Biometric photos and {profiles_deleted} face embedding profile(s) successfully deleted from database.",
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
        Deletes a student record, face templates, and submissions completely from the database.
        Restricted strictly to DEVELOPER / SUPER_ADMIN roles.
        """
        if user.role not in (UserRole.DEVELOPER, UserRole.SUPER_ADMIN):
            raise PermissionDeniedError(
                message="Deleting student records requires DEVELOPER or SUPER_ADMIN role.",
                reason_code="DEVELOPER_PRIVILEGE_REQUIRED",
            )

        student = db.get(Student, student_id)
        if not student:
            student = db.execute(select(Student).where(Student.roll_number == student_id)).scalar_one_or_none()
        if not student:
            raise ResourceNotFoundError(resource="Student", identifier=student_id)

        roll = student.roll_number
        name = student.full_name
        sid = student.id

        # Delete dependent records across all referencing foreign key tables
        db.execute(text("DELETE FROM snapshot_student_items WHERE student_id = :sid"), {"sid": sid})
        db.execute(text("UPDATE face_evidences SET candidate_student_id = NULL WHERE candidate_student_id = :sid"), {"sid": sid})
        db.execute(text("DELETE FROM attendance_records WHERE student_id = :sid"), {"sid": sid})
        db.execute(text("DELETE FROM attendance_appeals WHERE student_id = :sid"), {"sid": sid})
        db.execute(text("DELETE FROM student_data_corrections WHERE student_id = :sid"), {"sid": sid})
        db.execute(text("DELETE FROM enrollment_profiles WHERE student_id = :sid"), {"sid": sid})
        db.execute(text("DELETE FROM enrollments WHERE student_id = :sid"), {"sid": sid})
        db.execute(text("DELETE FROM users WHERE student_id = :sid"), {"sid": sid})
        db.execute(text("DELETE FROM enrollment_submissions WHERE roll_number = :roll"), {"roll": roll})
        db.execute(text("DELETE FROM students WHERE id = :sid"), {"sid": sid})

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
        db.commit()

        return {
            "success": True,
            "roll_number": roll,
            "full_name": name,
            "message": f"Student {name} ({roll}) deleted permanently from the database.",
        }
