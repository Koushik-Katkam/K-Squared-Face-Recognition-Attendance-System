"""
K² FRS — Privileged Student Registry RBAC & Authorization Regression Tests.
Verifies strictly server-side role enforcement (SUPER_ADMIN only),
fail-closed 401 when unauthenticated, and 403 for insufficient roles or non-RBAC emails.
"""

import uuid
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import create_application
from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.domain.enums import UserRole
from app.domain.models.academic import User, Cohort
from app.domain.models.student import Student, EnrollmentProfile


@pytest.fixture
def registry_client(db_session: Session, seed_data):
    """Provides a TestClient with database session overridden and a SUPER_ADMIN account seeded."""
    principal = db_session.query(User).filter(User.role == UserRole.SUPER_ADMIN).first()
    if not principal:
        principal = User(
            email="registry-fixture@frs.kucet.ac.in",
            hashed_password=hash_password("Registry_Test_Password_99!"),
            role=UserRole.SUPER_ADMIN,
            department_id=seed_data["department"].id,
            is_active=True,
        )
        db_session.add(principal)
        db_session.commit()

    app = create_application()
    app.dependency_overrides[get_db] = lambda: db_session
    return TestClient(app)


def test_unauthenticated_requests_to_privileged_endpoints_fail_closed(db_session: Session, registry_client: TestClient):
    """Unauthenticated callers must receive HTTP 401 on privileged student modification endpoints."""
    student = db_session.query(Student).first()
    assert student is not None

    assert registry_client.patch(f"/api/v1/academic/students/{student.id}", json={"full_name": "Anon"}).status_code == 401
    assert registry_client.delete(f"/api/v1/academic/students/{student.id}/photo").status_code == 401
    assert registry_client.delete(f"/api/v1/academic/students/{student.id}").status_code == 401


def test_super_admin_can_update_student_details(db_session: Session, registry_client: TestClient):
    principal = db_session.query(User).filter(User.role == UserRole.SUPER_ADMIN).first()
    token = create_access_token(subject=principal.email, role="SUPER_ADMIN", additional_claims={"user_id": principal.id})
    headers = {"Authorization": f"Bearer {token}"}

    student = db_session.query(Student).first()
    assert student is not None
    original_name = student.full_name

    res = registry_client.patch(
        f"/api/v1/academic/students/{student.id}",
        headers=headers,
        json={"full_name": "Test Modified Name"},
    )
    assert res.status_code == 200
    assert res.json()["data"]["full_name"] == "Test Modified Name"

    res_restore = registry_client.patch(
        f"/api/v1/academic/students/{student.id}",
        headers=headers,
        json={"full_name": original_name},
    )
    assert res_restore.status_code == 200
    assert res_restore.json()["data"]["full_name"] == original_name


def test_non_privileged_roles_and_personal_email_cannot_bypass_rbac(db_session: Session, registry_client: TestClient, seed_data):
    """FACULTY and department ADMIN receive 403 Forbidden regardless of email string."""
    faculty = db_session.query(User).filter(User.role == UserRole.FACULTY).first()
    assert faculty is not None

    token = create_access_token(subject=faculty.email, role="FACULTY", additional_claims={"user_id": faculty.id})
    headers = {"Authorization": f"Bearer {token}"}

    student = db_session.query(Student).first()
    res = registry_client.patch(
        f"/api/v1/academic/students/{student.id}",
        headers=headers,
        json={"full_name": "Unauthorized Hack Name"},
    )
    assert res.status_code == 403

    # Regression check: former hardcoded email with FACULTY role must receive 403
    email_spoof_user = User(
        email="koushikkatkam@gmail.com",
        hashed_password=hash_password("pw"),
        role=UserRole.FACULTY,
        department_id=seed_data["department"].id,
        is_active=True,
    )
    db_session.add(email_spoof_user)
    db_session.commit()
    spoof_token = create_access_token(
        subject=email_spoof_user.email,
        role="FACULTY",
        additional_claims={"user_id": email_spoof_user.id},
    )
    res_spoof = registry_client.patch(
        f"/api/v1/academic/students/{student.id}",
        headers={"Authorization": f"Bearer {spoof_token}"},
        json={"full_name": "Backdoor Attempt"},
    )
    assert res_spoof.status_code == 403


def test_super_admin_can_delete_student_photo_and_profiles(db_session: Session, registry_client: TestClient):
    principal = db_session.query(User).filter(User.role == UserRole.SUPER_ADMIN).first()
    token = create_access_token(subject=principal.email, role="SUPER_ADMIN", additional_claims={"user_id": principal.id})
    headers = {"Authorization": f"Bearer {token}"}

    cohort = db_session.query(Cohort).first()
    assert cohort is not None

    temp_id = str(uuid.uuid4())
    temp_student = Student(
        id=temp_id,
        roll_number=f"TEST_DEL_{temp_id[:6]}",
        full_name="Temp Delete Test Student",
        cohort_id=cohort.id,
        is_active=True,
    )
    db_session.add(temp_student)
    db_session.flush()

    temp_profile = EnrollmentProfile(
        id=str(uuid.uuid4()),
        student_id=temp_id,
        model_artifact_id="test_sha",
        embedding_namespace="sface_128d_v1",
        embedding_dimension=128,
        vector_data=[0.1] * 128,
        profile_version=1,
        is_active=True,
    )
    db_session.add(temp_profile)
    db_session.commit()

    admin = db_session.query(User).filter(User.role == UserRole.ADMIN).first()
    if admin:
        admin_token = create_access_token(subject=admin.email, role="ADMIN", additional_claims={"user_id": admin.id})
        res_admin = registry_client.delete(
            f"/api/v1/academic/students/{temp_id}/photo",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert res_admin.status_code == 403

    res = registry_client.delete(
        f"/api/v1/academic/students/{temp_id}/photo",
        headers=headers,
    )
    assert res.status_code == 200
    assert res.json()["data"]["success"] is True

    remaining = db_session.query(EnrollmentProfile).filter(EnrollmentProfile.student_id == temp_id).count()
    assert remaining == 0

    db_session.delete(temp_student)
    db_session.commit()


def test_super_admin_can_delete_student_completely(db_session: Session, registry_client: TestClient):
    principal = db_session.query(User).filter(User.role == UserRole.SUPER_ADMIN).first()
    token = create_access_token(subject=principal.email, role="SUPER_ADMIN", additional_claims={"user_id": principal.id})
    headers = {"Authorization": f"Bearer {token}"}

    cohort = db_session.query(Cohort).first()
    assert cohort is not None

    temp_id = str(uuid.uuid4())
    temp_student = Student(
        id=temp_id,
        roll_number=f"TEST_STUD_DEL_{temp_id[:6]}",
        full_name="Temp Complete Delete Student",
        cohort_id=cohort.id,
        is_active=True,
    )
    db_session.add(temp_student)
    db_session.commit()

    admin = db_session.query(User).filter(User.role == UserRole.ADMIN).first()
    if admin:
        admin_token = create_access_token(subject=admin.email, role="ADMIN", additional_claims={"user_id": admin.id})
        res_admin = registry_client.delete(
            f"/api/v1/academic/students/{temp_id}",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert res_admin.status_code == 403

    res = registry_client.delete(
        f"/api/v1/academic/students/{temp_id}",
        headers=headers,
    )
    assert res.status_code == 200
    assert res.json()["data"]["success"] is True

    check = db_session.query(Student).filter(Student.id == temp_id).first()
    assert check is None


def test_student_with_history_can_only_be_withdrawn(db_session, seed_data, registry_client):
    from app.services.academic_service import AcademicService
    from app.core.errors import BusinessRuleViolationError

    student = seed_data["students"][0]
    principal = db_session.query(User).filter_by(role=UserRole.SUPER_ADMIN).one()
    with pytest.raises(BusinessRuleViolationError) as error:
        AcademicService.delete_student(db_session, student.id, principal, "retain-academic-history")
    assert error.value.reason_code == "STUDENT_HISTORY_REQUIRES_WITHDRAWAL"
    assert db_session.get(Student, student.id) is not None
    assert student.enrollments
