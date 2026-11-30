"""
K² FRS — Academic Administration Endpoints.
Guarded by ADMIN role. Configuration is represented as data, not code branches.
"""

from typing import List, Optional
from fastapi import APIRouter, Depends, status, UploadFile, File, Response
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.api.dependencies import get_current_user, get_optional_current_user, require_roles, get_correlation_id
from app.core.database import get_db
from app.core.errors import PermissionDeniedError
from app.domain.enums import UserRole
from app.domain.models.academic import User
from app.schemas.academic import (
    DepartmentCreate,
    DepartmentUpdate,
    DepartmentResponse,
    CohortCreate,
    CohortUpdate,
    CohortResponse,
    AcademicYearCreate,
    AcademicYearUpdate,
    AcademicYearResponse,
    TermCreate,
    TermUpdate,
    TermResponse,
    SubjectCreate,
    SubjectUpdate,
    SubjectResponse,
    SubjectOfferingCreate,
    SubjectOfferingUpdate,
    SubjectOfferingResponse,
    AuthorizedClassGroupCreate,
    AuthorizedClassGroupResponse,
    FacultyAssignmentCreate,
    FacultyAssignmentUpdate,
    FacultyAssignmentResponse,
    TimetableSlotCreate,
    TimetableSlotUpdate,
    TimetableSlotResponse,
    FacultySubstitutionCreate,
    FacultySubstitutionResponse,
    TimetableExceptionCreate,
    TimetableExceptionResponse,
    FacultyScheduleEntry,
    StudentCreate,
    StudentUpdate,
    StudentResponse,
    StudentLifecycleUpdate,
    CohortRolloverRequest,
    CohortRolloverResponse,
    EnrollmentCreate,
    EnrollmentResponse,
)
from app.schemas.common import ResponseEnvelope
from app.services.academic_service import AcademicService
from app.services.ingress_service import read_upload_bounded

router = APIRouter(prefix="/academic", tags=["Academic Administration"])


@router.post("/departments", response_model=ResponseEnvelope[DepartmentResponse], status_code=status.HTTP_201_CREATED)
def create_department(
    data: DepartmentCreate,
    db: Session = Depends(get_db),
    admin_user=Depends(require_roles([UserRole.SUPER_ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    dept = AcademicService.create_department(db, data)
    return ResponseEnvelope(data=DepartmentResponse.model_validate(dept), correlation_id=correlation_id)


@router.get("/departments", response_model=ResponseEnvelope[List[DepartmentResponse]])
def list_departments(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    correlation_id: str = Depends(get_correlation_id),
):
    depts = AcademicService.get_departments(db)
    items = [DepartmentResponse.model_validate(d) for d in depts]
    return ResponseEnvelope(data=items, correlation_id=correlation_id)


@router.post("/cohorts", response_model=ResponseEnvelope[CohortResponse], status_code=status.HTTP_201_CREATED)
def create_cohort(
    data: CohortCreate,
    db: Session = Depends(get_db),
    admin_user=Depends(require_roles([UserRole.ADMIN, UserRole.SUPER_ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    cohort = AcademicService.create_cohort(db, data, user=admin_user)
    return ResponseEnvelope(data=CohortResponse.model_validate(cohort), correlation_id=correlation_id)


@router.get("/cohorts", response_model=ResponseEnvelope[List[CohortResponse]])
def list_cohorts(
    department_id: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    correlation_id: str = Depends(get_correlation_id),
):
    cohorts = AcademicService.get_cohorts(db, department_id=department_id, user=current_user)
    items = [CohortResponse.model_validate(c) for c in cohorts]
    return ResponseEnvelope(data=items, correlation_id=correlation_id)


@router.post("/academic-years", response_model=ResponseEnvelope[AcademicYearResponse], status_code=status.HTTP_201_CREATED)
def create_academic_year(
    data: AcademicYearCreate,
    db: Session = Depends(get_db),
    admin_user=Depends(require_roles([UserRole.SUPER_ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    ay = AcademicService.create_academic_year(db, data)
    return ResponseEnvelope(data=AcademicYearResponse.model_validate(ay), correlation_id=correlation_id)


@router.get("/academic-years", response_model=ResponseEnvelope[List[AcademicYearResponse]])
def list_academic_years(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    correlation_id: str = Depends(get_correlation_id),
):
    years = AcademicService.get_academic_years(db)
    items = [AcademicYearResponse.model_validate(y) for y in years]
    return ResponseEnvelope(data=items, correlation_id=correlation_id)


@router.post("/terms", response_model=ResponseEnvelope[TermResponse], status_code=status.HTTP_201_CREATED)
def create_term(
    data: TermCreate,
    db: Session = Depends(get_db),
    admin_user=Depends(require_roles([UserRole.SUPER_ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    term = AcademicService.create_term(db, data)
    return ResponseEnvelope(data=TermResponse.model_validate(term), correlation_id=correlation_id)


@router.get("/terms", response_model=ResponseEnvelope[List[TermResponse]])
def list_terms(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    correlation_id: str = Depends(get_correlation_id),
):
    terms = AcademicService.get_terms(db)
    items = [TermResponse.model_validate(t) for t in terms]
    return ResponseEnvelope(data=items, correlation_id=correlation_id)


@router.post("/subjects", response_model=ResponseEnvelope[SubjectResponse], status_code=status.HTTP_201_CREATED)
def create_subject(
    data: SubjectCreate,
    db: Session = Depends(get_db),
    admin_user=Depends(require_roles([UserRole.ADMIN, UserRole.SUPER_ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    subject = AcademicService.create_subject(db, data, user=admin_user)
    return ResponseEnvelope(data=SubjectResponse.model_validate(subject), correlation_id=correlation_id)


@router.get("/subjects", response_model=ResponseEnvelope[List[SubjectResponse]])
def list_subjects(
    department_id: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    correlation_id: str = Depends(get_correlation_id),
):
    subjects = AcademicService.get_subjects(db, department_id=department_id, user=current_user)
    items = [SubjectResponse.model_validate(s) for s in subjects]
    return ResponseEnvelope(data=items, correlation_id=correlation_id)


@router.post("/offerings", response_model=ResponseEnvelope[SubjectOfferingResponse], status_code=status.HTTP_201_CREATED)
def create_offering(
    data: SubjectOfferingCreate,
    db: Session = Depends(get_db),
    admin_user=Depends(require_roles([UserRole.ADMIN, UserRole.SUPER_ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    offering = AcademicService.create_offering(db, data, user=admin_user)
    return ResponseEnvelope(data=SubjectOfferingResponse.model_validate(offering), correlation_id=correlation_id)


@router.get("/offerings", response_model=ResponseEnvelope[List[SubjectOfferingResponse]])
def list_offerings(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    correlation_id: str = Depends(get_correlation_id),
):
    from app.domain.models.academic import Cohort, Faculty, FacultyAssignment, Subject
    from app.domain.models.student import Student

    offerings = AcademicService.get_offerings(db, user=current_user)

    # If the user is a faculty member, strictly filter to their actively assigned offerings
    if current_user.role in (UserRole.FACULTY, UserRole.SUB_ADMIN) or str(current_user.role) in ("FACULTY", "SUB_ADMIN"):
        faculty = db.query(Faculty).filter_by(user_id=current_user.id).first()
        if not faculty:
            offerings = []
        else:
            assigned_offering_ids = {
                a.offering_id for a in faculty.assignments if a.is_active
            }
            offerings = [o for o in offerings if o.id in assigned_offering_ids]

    subject_map = {s.id: s for s in db.query(Subject).all()}
    cohort_map = {c.id: c for c in db.query(Cohort).all()}

    items = []
    for o in offerings:
        sub = subject_map.get(o.subject_id)
        coh = cohort_map.get(o.primary_cohort_id)
        sub_name = sub.name if sub else "Subject Offering"
        sub_code = sub.code if sub else ""
        cohort_name = coh.name if coh else "Active Cohort"
        student_count = db.query(Student).filter_by(cohort_id=o.primary_cohort_id).count() if coh else 0

        item = SubjectOfferingResponse(
            id=o.id,
            subject_id=o.subject_id,
            term_id=o.term_id,
            primary_cohort_id=o.primary_cohort_id,
            section=o.section,
            is_active=o.is_active,
            subject_code=sub_code,
            subject_name=sub_name,
            subjectName=f"{sub_name} ({sub_code})" if sub_code else sub_name,
            cohort_name=cohort_name,
            cohort=cohort_name,
            enrolled_count=student_count,
            enrolledCount=student_count,
        )
        items.append(item)

    return ResponseEnvelope(data=items, correlation_id=correlation_id)


@router.get("/class-packs/public-key", response_model=ResponseEnvelope[dict])
def get_class_pack_signing_public_key(
    correlation_id: str = Depends(get_correlation_id),
):
    """Returns the ECDSA P-256 public key (Uncompressed SEC1 Base64) used to verify downloaded class packs."""
    from app.core.class_pack_crypto import get_public_key_uncompressed_b64
    return ResponseEnvelope(
        data={
            "algorithm": "ECDSA-P256-SHA256",
            "public_key_uncompressed_b64": get_public_key_uncompressed_b64(),
        },
        correlation_id=correlation_id,
    )


@router.get("/offerings/{offering_id}/class-pack", response_model=ResponseEnvelope[dict])
def get_offering_class_pack(
    offering_id: str,
    response: Response,
    embedding_namespace: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    correlation_id: str = Depends(get_correlation_id),
):
    """
    Downloads an authorized offline class database pack for mobile caching (MOB-05, Section 4.4).
    Includes enrolled student roster metadata, active biometric templates, HMAC integrity signature,
    and no-store cache control headers.
    """
    response.headers["Cache-Control"] = "no-store, no-cache, private, must-revalidate"
    response.headers["Pragma"] = "no-cache"
    class_pack = AcademicService.get_offering_class_pack(
        db, offering_id=offering_id, user=current_user, correlation_id=correlation_id, requested_namespace=embedding_namespace
    )
    return ResponseEnvelope(data=class_pack, correlation_id=correlation_id)


@router.post("/groups", response_model=ResponseEnvelope[AuthorizedClassGroupResponse], status_code=status.HTTP_201_CREATED)
def create_authorized_group(
    data: AuthorizedClassGroupCreate,
    db: Session = Depends(get_db),
    admin_user=Depends(require_roles([UserRole.ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    group = AcademicService.create_authorized_group(db, data)
    res = AuthorizedClassGroupResponse(
        id=group.id,
        offering_id=group.offering_id,
        group_name=group.group_name,
        is_active=group.is_active,
        member_cohort_ids=data.cohort_ids,
    )
    return ResponseEnvelope(data=res, correlation_id=correlation_id)


@router.get("/groups", response_model=ResponseEnvelope[List[AuthorizedClassGroupResponse]])
def list_authorized_groups(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    correlation_id: str = Depends(get_correlation_id),
):
    groups = AcademicService.get_groups(db)
    items = [
        AuthorizedClassGroupResponse(
            id=g.id,
            offering_id=g.offering_id,
            group_name=g.group_name,
            is_active=g.is_active,
            member_cohort_ids=[m.cohort_id for m in g.member_cohorts],
        )
        for g in groups
    ]
    return ResponseEnvelope(data=items, correlation_id=correlation_id)


@router.post("/faculty-assignments", response_model=ResponseEnvelope[FacultyAssignmentResponse], status_code=status.HTTP_201_CREATED)
def assign_faculty(
    data: FacultyAssignmentCreate,
    db: Session = Depends(get_db),
    admin_user=Depends(require_roles([UserRole.ADMIN, UserRole.SUPER_ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    assignment = AcademicService.assign_faculty(db, data)
    return ResponseEnvelope(data=FacultyAssignmentResponse.model_validate(assignment), correlation_id=correlation_id)


@router.patch("/faculty-assignments/{assignment_id}", response_model=ResponseEnvelope[FacultyAssignmentResponse])
def update_faculty_assignment(
    assignment_id: str,
    data: FacultyAssignmentUpdate,
    db: Session = Depends(get_db),
    admin_user: User = Depends(require_roles([UserRole.ADMIN, UserRole.SUPER_ADMIN, UserRole.DEVELOPER])),
    correlation_id: str = Depends(get_correlation_id),
):
    """Updates validity dates (start_date, end_date) or active flag of a faculty teaching assignment."""
    assignment = AcademicService.update_faculty_assignment(
        db=db,
        assignment_id=assignment_id,
        start_date=data.start_date,
        end_date=data.end_date,
        is_active=data.is_active,
        user=admin_user,
        correlation_id=correlation_id,
    )
    return ResponseEnvelope(data=FacultyAssignmentResponse.model_validate(assignment), correlation_id=correlation_id)


@router.get("/faculty-assignments", response_model=ResponseEnvelope[List[FacultyAssignmentResponse]])
def list_faculty_assignments(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    correlation_id: str = Depends(get_correlation_id),
):
    assignments = AcademicService.get_faculty_assignments(db)
    items = [FacultyAssignmentResponse.model_validate(a) for a in assignments]
    return ResponseEnvelope(data=items, correlation_id=correlation_id)


@router.post("/students", response_model=ResponseEnvelope[StudentResponse], status_code=status.HTTP_201_CREATED)
def create_student(
    data: StudentCreate,
    db: Session = Depends(get_db),
    admin_user=Depends(require_roles([UserRole.ADMIN, UserRole.SUPER_ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    student = AcademicService.create_student(db, data, user=admin_user)
    return ResponseEnvelope(data=StudentResponse.model_validate(student), correlation_id=correlation_id)


@router.get("/students", response_model=ResponseEnvelope[List[StudentResponse]])
def list_students(
    cohort_id: Optional[str] = None,
    limit: int = 200,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    correlation_id: str = Depends(get_correlation_id),
):
    """
    Lists students with strict object-level authorization:
    - Admin / Developer: institutional scope across all cohorts.
    - Faculty: scoped only to students in cohorts or enrollments assigned to the instructor.
    """
    students = AcademicService.get_students_scoped(
        db=db,
        user=current_user,
        cohort_id=cohort_id,
        limit=limit,
    )
    items = [StudentResponse.model_validate(s) for s in students]
    return ResponseEnvelope(data=items, correlation_id=correlation_id)


@router.post("/enrollments", response_model=ResponseEnvelope[EnrollmentResponse], status_code=status.HTTP_201_CREATED)
def enroll_student(
    data: EnrollmentCreate,
    db: Session = Depends(get_db),
    admin_user=Depends(require_roles([UserRole.ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    enrollment = AcademicService.enroll_student(db, data)
    return ResponseEnvelope(data=EnrollmentResponse.model_validate(enrollment), correlation_id=correlation_id)


@router.post("/seed-kucet", response_model=ResponseEnvelope[dict], status_code=status.HTTP_200_OK)
def seed_kucet(
    db: Session = Depends(get_db),
    admin_user=Depends(require_roles([UserRole.ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    from app.seeds.kucet_seed import seed_kucet_institutional_data
    stats = seed_kucet_institutional_data(db)
    return ResponseEnvelope(data=stats, correlation_id=correlation_id)


@router.post("/import/students/csv", response_model=ResponseEnvelope[dict], status_code=status.HTTP_200_OK)
def import_students_csv(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    admin_user=Depends(require_roles([UserRole.ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    """
    Bulk import students from CSV file.
    Expected headers: roll_number,full_name,institutional_email,cohort_id
    """
    import csv
    import io
    from app.domain.models.academic import Cohort
    from app.domain.models.student import Student
    from app.api.dependencies import check_department_access

    content = read_upload_bounded(file.file, max_bytes=5 * 1024 * 1024)
    text = content.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))

    imported = 0
    skipped = 0
    errors = []
    cohort_cache: dict[str, Optional[Cohort]] = {}
    seen_rolls: set[str] = set()

    for row_idx, row in enumerate(reader, start=2):
        roll = (row.get("roll_number") or "").strip()
        name = (row.get("full_name") or "").strip()
        email = (row.get("institutional_email") or "").strip() or None
        cohort_id = (row.get("cohort_id") or "").strip()

        if not roll or not name or not cohort_id:
            errors.append(f"Row {row_idx}: roll_number, full_name, and cohort_id are required.")
            skipped += 1
            continue

        if cohort_id not in cohort_cache:
            cohort_cache[cohort_id] = db.get(Cohort, cohort_id)
        cohort = cohort_cache[cohort_id]
        if not cohort:
            errors.append(f"Row {row_idx}: cohort_id '{cohort_id}' not found.")
            skipped += 1
            continue
        check_department_access(admin_user, cohort.department_id)

        if roll in seen_rolls:
            skipped += 1
            continue
        existing = db.query(Student).filter_by(roll_number=roll).first()
        if existing:
            skipped += 1
            continue

        seen_rolls.add(roll)
        student = Student(
            roll_number=roll,
            full_name=name,
            institutional_email=email,
            cohort_id=cohort_id,
        )
        db.add(student)
        imported += 1

    db.commit()
    return ResponseEnvelope(
        data={"imported_count": imported, "skipped_count": skipped, "errors": errors},
        correlation_id=correlation_id,
    )


@router.put("/departments/{department_id}", response_model=ResponseEnvelope[DepartmentResponse])
def update_department(
    department_id: str,
    data: DepartmentUpdate,
    db: Session = Depends(get_db),
    admin_user=Depends(require_roles([UserRole.SUPER_ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    dept = AcademicService.update_department(db, department_id, data)
    return ResponseEnvelope(data=DepartmentResponse.model_validate(dept), correlation_id=correlation_id)


@router.put("/cohorts/{cohort_id}", response_model=ResponseEnvelope[CohortResponse])
def update_cohort(
    cohort_id: str,
    data: CohortUpdate,
    db: Session = Depends(get_db),
    admin_user=Depends(require_roles([UserRole.ADMIN, UserRole.SUPER_ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    cohort = AcademicService.update_cohort(db, cohort_id, data, user=admin_user)
    return ResponseEnvelope(data=CohortResponse.model_validate(cohort), correlation_id=correlation_id)


@router.put("/academic-years/{academic_year_id}", response_model=ResponseEnvelope[AcademicYearResponse])
def update_academic_year(
    academic_year_id: str,
    data: AcademicYearUpdate,
    db: Session = Depends(get_db),
    admin_user=Depends(require_roles([UserRole.SUPER_ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    ay = AcademicService.update_academic_year(db, academic_year_id, data)
    return ResponseEnvelope(data=AcademicYearResponse.model_validate(ay), correlation_id=correlation_id)


@router.put("/terms/{term_id}", response_model=ResponseEnvelope[TermResponse])
def update_term(
    term_id: str,
    data: TermUpdate,
    db: Session = Depends(get_db),
    admin_user=Depends(require_roles([UserRole.SUPER_ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    term = AcademicService.update_term(db, term_id, data, admin_user, correlation_id)
    return ResponseEnvelope(data=TermResponse.model_validate(term), correlation_id=correlation_id)


@router.put("/subjects/{subject_id}", response_model=ResponseEnvelope[SubjectResponse])
def update_subject(
    subject_id: str,
    data: SubjectUpdate,
    db: Session = Depends(get_db),
    admin_user=Depends(require_roles([UserRole.ADMIN, UserRole.SUPER_ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    subject = AcademicService.update_subject(db, subject_id, data, user=admin_user)
    return ResponseEnvelope(data=SubjectResponse.model_validate(subject), correlation_id=correlation_id)


@router.put("/offerings/{offering_id}", response_model=ResponseEnvelope[SubjectOfferingResponse])
def update_offering(
    offering_id: str,
    data: SubjectOfferingUpdate,
    db: Session = Depends(get_db),
    admin_user=Depends(require_roles([UserRole.ADMIN, UserRole.SUPER_ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    offering = AcademicService.update_offering(db, offering_id, data, user=admin_user)
    return ResponseEnvelope(data=SubjectOfferingResponse.model_validate(offering), correlation_id=correlation_id)


@router.patch("/students/{student_id}/lifecycle", response_model=ResponseEnvelope[StudentResponse])
def update_student_lifecycle(
    student_id: str,
    data: StudentLifecycleUpdate,
    db: Session = Depends(get_db),
    admin_user: User = Depends(require_roles([UserRole.ADMIN, UserRole.SUPER_ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    student = AcademicService.update_student_lifecycle(
        db=db,
        student_id=student_id,
        status=data.status,
        reason=data.reason,
        user=admin_user,
        correlation_id=correlation_id,
    )
    return ResponseEnvelope(data=StudentResponse.model_validate(student), correlation_id=correlation_id)


@router.post("/cohorts/rollover", response_model=ResponseEnvelope[CohortRolloverResponse], status_code=status.HTTP_200_OK)
def rollover_cohort(
    data: CohortRolloverRequest,
    db: Session = Depends(get_db),
    admin_user: User = Depends(require_roles([UserRole.ADMIN, UserRole.SUPER_ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    result = AcademicService.rollover_cohort(
        db=db,
        from_cohort_id=data.from_cohort_id,
        to_cohort_id=data.to_cohort_id,
        reason=data.reason,
        user=admin_user,
        correlation_id=correlation_id,
    )
    return ResponseEnvelope(data=CohortRolloverResponse(**result), correlation_id=correlation_id)


get_privileged_registry_user = require_roles([UserRole.DEVELOPER, UserRole.SUPER_ADMIN])


@router.patch("/students/{student_id}", response_model=ResponseEnvelope[StudentResponse])
def update_student_details(
    student_id: str,
    data: StudentUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_privileged_registry_user),
    correlation_id: str = Depends(get_correlation_id),
):
    """
    Privileged admin endpoint: updates student names, roll numbers, emails, or status.
    Strictly restricted to DEVELOPER / SUPER_ADMIN via server-side RBAC.
    """
    student = AcademicService.update_student(
        db=db,
        student_id=student_id,
        data=data,
        user=current_user,
        correlation_id=correlation_id,
    )
    return ResponseEnvelope(data=StudentResponse.model_validate(student), correlation_id=correlation_id)


@router.delete("/students/{student_id}/photo", response_model=ResponseEnvelope[dict])
def delete_student_biometric_photo(
    student_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_privileged_registry_user),
    correlation_id: str = Depends(get_correlation_id),
):
    """
    Privileged admin endpoint: purges biometric face templates and portraits for a student.
    Strictly restricted to DEVELOPER / SUPER_ADMIN via server-side RBAC.
    """
    res = AcademicService.delete_student_photo(
        db=db,
        student_id=student_id,
        user=current_user,
        correlation_id=correlation_id,
    )
    return ResponseEnvelope(data=res, correlation_id=correlation_id)


@router.post("/students/{student_id}/photo", response_model=ResponseEnvelope[dict])
def update_student_biometric_photo(
    student_id: str,
    photo: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_privileged_registry_user),
    correlation_id: str = Depends(get_correlation_id),
):
    """
    Privileged admin endpoint: uploads/replaces a student's biometric portrait.
    Uploads to Cloudinary and generates multi-model embeddings (Option 1, Option 3, Fine-Tuned).
    Strictly restricted to DEVELOPER / SUPER_ADMIN via server-side RBAC.
    """
    file_bytes = read_upload_bounded(photo.file)
    res = AcademicService.update_student_photo(
        db=db,
        student_id=student_id,
        file_bytes=file_bytes,
        user=current_user,
        correlation_id=correlation_id,
    )
    return ResponseEnvelope(data=res, correlation_id=correlation_id)


@router.delete("/students/{student_id}", response_model=ResponseEnvelope[dict])
def delete_student_record(
    student_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_privileged_registry_user),
    correlation_id: str = Depends(get_correlation_id),
):
    """
    Privileged admin endpoint: permanently deletes a student record, face templates, and submissions.
    Strictly restricted to DEVELOPER / SUPER_ADMIN via server-side RBAC.
    """
    res = AcademicService.delete_student(
        db=db,
        student_id=student_id,
        user=current_user,
        correlation_id=correlation_id,
    )
    return ResponseEnvelope(data=res, correlation_id=correlation_id)


@router.get("/faculty", response_model=ResponseEnvelope[List[dict]])
def list_faculty_directory(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([UserRole.ADMIN, UserRole.SUPER_ADMIN, UserRole.DEVELOPER])),
    correlation_id: str = Depends(get_correlation_id),
):
    """Lists faculty profiles scoped to admin department for timetable and substitution scheduling."""
    from app.domain.models.academic import Faculty
    stmt = select(Faculty).order_by(Faculty.full_name)
    if current_user.role == UserRole.ADMIN and current_user.department_id:
        stmt = stmt.where(Faculty.department_id == current_user.department_id)
    rows = list(db.execute(stmt).scalars().all())
    return ResponseEnvelope(
        data=[
            {
                "id": f.id,
                "employee_id": f.employee_id,
                "full_name": f.full_name,
                "department_id": f.department_id,
            }
            for f in rows
        ],
        correlation_id=correlation_id,
    )


@router.post("/timetable", response_model=ResponseEnvelope[TimetableSlotResponse], status_code=status.HTTP_201_CREATED)
def create_timetable_slot(
    data: TimetableSlotCreate,
    db: Session = Depends(get_db),
    admin_user: User = Depends(require_roles([UserRole.ADMIN, UserRole.SUPER_ADMIN, UserRole.DEVELOPER])),
    correlation_id: str = Depends(get_correlation_id),
):
    slot = AcademicService.create_timetable_slot(db=db, data=data, user=admin_user)
    return ResponseEnvelope(data=TimetableSlotResponse.model_validate(slot), correlation_id=correlation_id)


@router.get("/timetable", response_model=ResponseEnvelope[List[TimetableSlotResponse]])
def list_timetable_slots(
    offering_id: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([UserRole.FACULTY, UserRole.SUB_ADMIN, UserRole.ADMIN, UserRole.SUPER_ADMIN, UserRole.DEVELOPER])),
    correlation_id: str = Depends(get_correlation_id),
):
    slots = AcademicService.list_timetable_slots(db=db, user=current_user, offering_id=offering_id)
    return ResponseEnvelope(
        data=[TimetableSlotResponse.model_validate(s) for s in slots],
        correlation_id=correlation_id,
    )


@router.patch("/timetable/{slot_id}", response_model=ResponseEnvelope[TimetableSlotResponse])
def update_timetable_slot(
    slot_id: str,
    data: TimetableSlotUpdate,
    db: Session = Depends(get_db),
    admin_user: User = Depends(require_roles([UserRole.ADMIN, UserRole.SUPER_ADMIN, UserRole.DEVELOPER])),
    correlation_id: str = Depends(get_correlation_id),
):
    slot = AcademicService.update_timetable_slot(db=db, slot_id=slot_id, data=data, user=admin_user)
    return ResponseEnvelope(data=TimetableSlotResponse.model_validate(slot), correlation_id=correlation_id)


@router.post("/substitutions", response_model=ResponseEnvelope[FacultySubstitutionResponse], status_code=status.HTTP_201_CREATED)
def create_faculty_substitution(
    data: FacultySubstitutionCreate,
    db: Session = Depends(get_db),
    admin_user: User = Depends(require_roles([UserRole.ADMIN, UserRole.SUPER_ADMIN, UserRole.DEVELOPER])),
    correlation_id: str = Depends(get_correlation_id),
):
    sub = AcademicService.create_faculty_substitution(db=db, data=data, user=admin_user)
    return ResponseEnvelope(data=FacultySubstitutionResponse.model_validate(sub), correlation_id=correlation_id)


@router.get("/substitutions", response_model=ResponseEnvelope[List[FacultySubstitutionResponse]])
def list_faculty_substitutions(
    offering_id: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([UserRole.FACULTY, UserRole.SUB_ADMIN, UserRole.ADMIN, UserRole.SUPER_ADMIN, UserRole.DEVELOPER])),
    correlation_id: str = Depends(get_correlation_id),
):
    subs = AcademicService.list_faculty_substitutions(db=db, user=current_user, offering_id=offering_id)
    return ResponseEnvelope(
        data=[FacultySubstitutionResponse.model_validate(s) for s in subs],
        correlation_id=correlation_id,
    )


@router.post("/timetable-exceptions", response_model=ResponseEnvelope[TimetableExceptionResponse], status_code=status.HTTP_201_CREATED)
def create_timetable_exception(
    data: TimetableExceptionCreate,
    db: Session = Depends(get_db),
    admin_user: User = Depends(require_roles([UserRole.ADMIN, UserRole.SUPER_ADMIN, UserRole.DEVELOPER])),
    correlation_id: str = Depends(get_correlation_id),
):
    exc = AcademicService.create_timetable_exception(db=db, data=data, user=admin_user)
    return ResponseEnvelope(data=TimetableExceptionResponse.model_validate(exc), correlation_id=correlation_id)


@router.get("/timetable-exceptions", response_model=ResponseEnvelope[List[TimetableExceptionResponse]])
def list_timetable_exceptions(
    offering_id: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([UserRole.FACULTY, UserRole.SUB_ADMIN, UserRole.ADMIN, UserRole.SUPER_ADMIN, UserRole.DEVELOPER])),
    correlation_id: str = Depends(get_correlation_id),
):
    excs = AcademicService.list_timetable_exceptions(db=db, user=current_user, offering_id=offering_id)
    return ResponseEnvelope(
        data=[TimetableExceptionResponse.model_validate(e) for e in excs],
        correlation_id=correlation_id,
    )


@router.get("/faculty/me/schedule", response_model=ResponseEnvelope[List[FacultyScheduleEntry]])
def get_my_faculty_schedule(
    days: int = 7,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([UserRole.FACULTY, UserRole.SUB_ADMIN, UserRole.ADMIN, UserRole.SUPER_ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    """Returns upcoming timetable schedule, active substitutions, and exceptions for the current faculty user."""
    from app.domain.models.academic import Faculty
    faculty = db.execute(select(Faculty).where(Faculty.user_id == current_user.id)).scalar_one_or_none()
    if not faculty:
        return ResponseEnvelope(data=[], correlation_id=correlation_id)
    entries = AcademicService.get_faculty_schedule(db=db, faculty_id=faculty.id, days=max(1, min(30, days)))
    return ResponseEnvelope(data=entries, correlation_id=correlation_id)



