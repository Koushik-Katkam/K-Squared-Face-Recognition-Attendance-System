"""Regression tests for Cloudflare Security Audit findings (BE-01..BE-08, INF-02)."""

import io
from fastapi.testclient import TestClient

from app.core.security import create_access_token, hash_password
from app.domain.enums import UserRole
from app.domain.models.academic import Cohort, Department, User
from app.main import create_application


def test_be02_demo_model_select_requires_admin_auth(db_session):
    app = create_application()
    from app.core.database import get_db

    app.dependency_overrides[get_db] = lambda: db_session
    client = TestClient(app)

    unauth_resp = client.post("/api/v1/demo/models/select", json={"model_id": "option3_sface"})
    assert unauth_resp.status_code == 401


def test_be03_be04_be05_token_version_and_sse_ticket_purpose_fail_closed(db_session):
    user = User(
        id="sec-user-1",
        email="secuser@kucet.ac.in",
        hashed_password=hash_password("StrongPass123!"),
        role=UserRole.FACULTY,
        department_id="dept-cse",
        token_version=2,
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()

    app = create_application()
    from app.core.database import get_db

    app.dependency_overrides[get_db] = lambda: db_session
    client = TestClient(app)

    # BE-04: token without token_version must fail closed
    no_ver_token = create_access_token(
        subject=user.id,
        role=UserRole.FACULTY.value,
        additional_claims={"user_id": user.id, "email": user.email, "token_version": None},
    )
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {no_ver_token}"}).status_code == 401

    # BE-05: sse_ticket token must be rejected on general API endpoints
    sse_ticket = create_access_token(
        subject=user.id,
        role=UserRole.FACULTY.value,
        additional_claims={
            "user_id": user.id,
            "email": user.email,
            "token_version": 2,
            "purpose": "sse_ticket",
        },
    )
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {sse_ticket}"}).status_code == 401

    # BE-05: regular access token must be rejected in ?ticket= query string
    access_tok = create_access_token(
        subject=user.id,
        role=UserRole.FACULTY.value,
        additional_claims={"user_id": user.id, "email": user.email, "token_version": 2},
    )
    stream_resp = client.get(f"/api/v1/events/stream?channels=dept:dept-cse&ticket={access_tok}")
    assert stream_resp.status_code == 401


def test_be06_import_students_csv_enforces_department_access(db_session):
    dept_cse = Department(id="dept-cse", name="CSE", code="CSE")
    dept_ece = Department(id="dept-ece", name="ECE", code="ECE")
    cohort_ece = Cohort(
        id="cohort-ece-1",
        department_id="dept-ece",
        name="ECE 2026",
        admission_year=2026,
        graduation_year=2030,
    )
    admin_cse = User(
        id="admin-cse-1",
        email="admin.cse@kucet.ac.in",
        hashed_password=hash_password("StrongPass123!"),
        role=UserRole.ADMIN,
        department_id="dept-cse",
        token_version=1,
        is_active=True,
    )
    db_session.add_all([dept_cse, dept_ece, cohort_ece, admin_cse])
    db_session.commit()

    token = create_access_token(
        subject=admin_cse.id,
        role=UserRole.ADMIN.value,
        additional_claims={
            "user_id": admin_cse.id,
            "email": admin_cse.email,
            "department_id": "dept-cse",
            "token_version": 1,
        },
    )

    app = create_application()
    from app.core.database import get_db

    app.dependency_overrides[get_db] = lambda: db_session
    client = TestClient(app)

    csv_bytes = b"roll_number,full_name,institutional_email,cohort_id\n26ECE001,Test Student,t@kucet.ac.in,cohort-ece-1\n"
    resp = client.post(
        "/api/v1/academic/import/students/csv",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": ("students.csv", io.BytesIO(csv_bytes), "text/csv")},
    )
    assert resp.status_code == 403
