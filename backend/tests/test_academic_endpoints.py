"""
K² FRS — Academic Core Hierarchy Endpoints Test Suite.
Verifies GET endpoints for departments, cohorts, terms, offerings, groups, and students.
Validates both unauthenticated rejection (401) and authorized ingestion (200).
"""

import pytest
from fastapi.testclient import TestClient
from app.main import create_application
from app.core.database import get_db
from app.core.security import create_access_token


@pytest.fixture
def auth_client(db_session, seed_data):
    """Provides a TestClient with database session overridden and admin auth token."""
    app = create_application()
    app.dependency_overrides[get_db] = lambda: db_session

    admin_user = seed_data["admin_user"]
    token = create_access_token(subject=str(admin_user.id), role="ADMIN")

    client = TestClient(app)
    client.headers.update({"Authorization": f"Bearer {token}"})
    return client


def test_unauthenticated_requests_rejected():
    """Unauthenticated access must be strictly rejected with 401 Unauthorized."""
    app = create_application()
    unauth_client = TestClient(app)

    endpoints = [
        "/api/v1/academic/departments",
        "/api/v1/academic/cohorts",
        "/api/v1/academic/terms",
        "/api/v1/academic/offerings",
        "/api/v1/academic/groups",
        "/api/v1/academic/students",
    ]
    for ep in endpoints:
        resp = unauth_client.get(ep)
        assert resp.status_code == 401


def test_academic_departments_endpoint(auth_client):
    response = auth_client.get("/api/v1/academic/departments")
    assert response.status_code == 200
    data = response.json()
    assert data["success"] is True
    assert isinstance(data["data"], list)
    assert len(data["data"]) > 0
    dept = data["data"][0]
    assert dept["code"] == "CSE"


def test_academic_cohorts_endpoint(auth_client):
    response = auth_client.get("/api/v1/academic/cohorts")
    assert response.status_code == 200
    data = response.json()
    assert data["success"] is True
    assert isinstance(data["data"], list)
    assert len(data["data"]) >= 2


def test_academic_terms_endpoint(auth_client):
    response = auth_client.get("/api/v1/academic/terms")
    assert response.status_code == 200
    data = response.json()
    assert data["success"] is True
    assert isinstance(data["data"], list)


def test_academic_offerings_endpoint(auth_client):
    response = auth_client.get("/api/v1/academic/offerings")
    assert response.status_code == 200
    data = response.json()
    assert data["success"] is True
    assert isinstance(data["data"], list)
    assert len(data["data"]) > 0


def test_academic_groups_endpoint(auth_client):
    response = auth_client.get("/api/v1/academic/groups")
    assert response.status_code == 200
    data = response.json()
    assert data["success"] is True
    assert isinstance(data["data"], list)


def test_academic_offering_class_pack_endpoint(auth_client, db_session, seed_data):
    """Verifies MOB-05 & Section 4.4: Authenticated faculty/admin can fetch class pack with security controls."""
    offerings_res = auth_client.get("/api/v1/academic/offerings")
    assert offerings_res.status_code == 200
    offerings = offerings_res.json()["data"]
    assert len(offerings) > 0
    offering_id = offerings[0]["id"]

    res = auth_client.get(f"/api/v1/academic/offerings/{offering_id}/class-pack")
    assert res.status_code == 200
    assert "no-store" in res.headers.get("cache-control", "").lower()
    pack = res.json()["data"]
    assert pack["pack_id"] == offering_id
    assert "students" in pack
    assert "subject_code" in pack
    assert "department" in pack
    assert "enrolled_student_count" in pack
    assert pack["schema_version"] == "1.0.0"
    assert pack["consent_version"] == "DPDP_ACT_2023_V1"
    assert "expires_at" in pack
    assert "model_artifact_hash" in pack
    assert len(pack["model_artifact_hash"]) == 64
    assert pack["size_bytes"] > 0
    assert len(pack["integrity_hmac_sha256"]) == 64
    for stu in pack["students"]:
        assert "biometric_consent_active" in stu
        assert "profile_version" in stu

    # Negative test 1: Student role strictly denied (Section 4.4)
    from app.domain.models.academic import User
    from app.domain.enums import UserRole
    from app.core.security import hash_password
    student_user = User(
        email="student@kucet.ac.in",
        hashed_password=hash_password("student_pass_123"),
        role=UserRole.STUDENT,
        department_id=seed_data["department"].id,
    )
    db_session.add(student_user)
    db_session.commit()

    student_token = create_access_token(subject=str(student_user.id), role="STUDENT")
    student_client = TestClient(auth_client.app)
    student_client.headers.update({"Authorization": f"Bearer {student_token}"})
    res_student = student_client.get(f"/api/v1/academic/offerings/{offering_id}/class-pack")
    assert res_student.status_code == 403
    assert res_student.json()["error"]["reason_code"] == "ROLE_NOT_AUTHORIZED_FOR_BIOMETRIC_DISTRIBUTION"

    # Negative test 2: Unauthenticated request strictly rejected (401)
    unauth_client = TestClient(auth_client.app)
    res_unauth = unauth_client.get(f"/api/v1/academic/offerings/{offering_id}/class-pack")
    assert res_unauth.status_code == 401

    # Negative test 3: Faculty with expired assignment date range strictly rejected (403)
    from datetime import date, timedelta
    from app.domain.models.academic import FacultyAssignment
    assignment = db_session.query(FacultyAssignment).filter_by(offering_id=offering_id).first()
    assert assignment is not None
    # Expire the assignment in the past
    assignment.start_date = date.today() - timedelta(days=60)
    assignment.end_date = date.today() - timedelta(days=1)
    db_session.commit()

    faculty_user = seed_data["faculty_user"]
    faculty_token = create_access_token(subject=str(faculty_user.id), role="FACULTY")
    fac_client = TestClient(auth_client.app)
    fac_client.headers.update({"Authorization": f"Bearer {faculty_token}"})
    res_expired = fac_client.get(f"/api/v1/academic/offerings/{offering_id}/class-pack")
    assert res_expired.status_code == 403
    assert res_expired.json()["error"]["reason_code"] == "ASSIGNMENT_DATE_OUT_OF_RANGE"

    # Admin updates assignment validity dates via PATCH
    patch_invalid = auth_client.patch(
        f"/api/v1/academic/faculty-assignments/{assignment.id}",
        json={"start_date": "2027-05-01", "end_date": "2027-01-01"},
    )
    assert patch_invalid.status_code == 422

    new_start = (date.today() - timedelta(days=2)).isoformat()
    new_end = (date.today() + timedelta(days=90)).isoformat()
    patch_ok = auth_client.patch(
        f"/api/v1/academic/faculty-assignments/{assignment.id}",
        json={"start_date": new_start, "end_date": new_end, "is_active": True},
    )
    assert patch_ok.status_code == 200
    assert patch_ok.json()["data"]["start_date"] == new_start
    assert patch_ok.json()["data"]["end_date"] == new_end


def test_academic_students_endpoint(auth_client):
    response = auth_client.get("/api/v1/academic/students")
    assert response.status_code == 200
    data = response.json()
    assert data["success"] is True
    assert isinstance(data["data"], list)
    assert len(data["data"]) == 3
    rolls = [s["roll_number"] for s in data["data"]]
    assert "23CSE01" in rolls
