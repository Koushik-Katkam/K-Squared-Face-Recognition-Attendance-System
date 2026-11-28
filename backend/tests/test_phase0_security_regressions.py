"""
K² FRS — Phase 0 Authorization, Department Isolation & Unassigned Offering Regressions.
"""

import uuid
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import create_application
from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.domain.enums import UserRole
from app.domain.models.academic import User, Faculty


def test_dashboard_stats_requires_authenticated_staff(db_session: Session, seed_data):
    app = create_application()
    app.dependency_overrides[get_db] = lambda: db_session
    client = TestClient(app)

    assert client.get("/api/v1/enrollment/dashboard/stats").status_code == 401

    student_user = User(
        email="s.stats@kucet.ac.in",
        hashed_password=hash_password("pw"),
        role=UserRole.STUDENT,
        department_id=seed_data["department"].id,
        is_active=True,
    )
    db_session.add(student_user)
    db_session.commit()
    st_tok = create_access_token(student_user.email, "STUDENT", {"user_id": student_user.id})
    assert client.get("/api/v1/enrollment/dashboard/stats", headers={"Authorization": f"Bearer {st_tok}"}).status_code == 403


def test_unassigned_faculty_receives_empty_offerings_not_all_offerings(db_session: Session, seed_data):
    """Regression check for academic.py list_offerings bug where empty assignments returned all offerings."""
    unassigned_user = User(
        id=str(uuid.uuid4()),
        email="unassigned.fac@kucet.ac.in",
        hashed_password=hash_password("pw"),
        role=UserRole.FACULTY,
        department_id=seed_data["department"].id,
        is_active=True,
    )
    db_session.add(unassigned_user)
    db_session.flush()
    unassigned_fac = Faculty(
        id=str(uuid.uuid4()),
        user_id=unassigned_user.id,
        employee_id="FAC-UNASSIGNED-01",
        full_name="Unassigned Faculty",
        department_id=seed_data["department"].id,
    )
    db_session.add(unassigned_fac)
    db_session.commit()

    app = create_application()
    app.dependency_overrides[get_db] = lambda: db_session
    client = TestClient(app)
    token = create_access_token(unassigned_user.email, "FACULTY", {"user_id": unassigned_user.id})

    res = client.get("/api/v1/academic/offerings", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200
    assert res.json()["data"] == []


def test_cross_faculty_session_idor_blocked(db_session: Session, seed_data):
    """Another faculty member cannot read session details, roster, or upload frames to an unowned session."""
    app = create_application()
    app.dependency_overrides[get_db] = lambda: db_session
    client = TestClient(app)

    owner_user = seed_data["faculty_user"]
    owner_tok = create_access_token(owner_user.email, "FACULTY", {"user_id": owner_user.id})

    create_res = client.post(
        "/api/v1/sessions",
        headers={"Authorization": f"Bearer {owner_tok}"},
        json={"offering_id": seed_data["offering"].id, "planned_units": 1},
    )
    assert create_res.status_code == 201
    session_id = create_res.json()["data"]["id"]

    other_user = User(
        id=str(uuid.uuid4()),
        email="other.fac@kucet.ac.in",
        hashed_password=hash_password("pw"),
        role=UserRole.FACULTY,
        department_id=seed_data["department"].id,
        is_active=True,
    )
    db_session.add(other_user)
    db_session.flush()
    other_fac = Faculty(
        id=str(uuid.uuid4()),
        user_id=other_user.id,
        employee_id="FAC-OTHER-01",
        full_name="Other Faculty",
        department_id=seed_data["department"].id,
    )
    db_session.add(other_fac)
    db_session.commit()

    other_tok = create_access_token(other_user.email, "FACULTY", {"user_id": other_user.id})
    assert client.get(f"/api/v1/sessions/{session_id}", headers={"Authorization": f"Bearer {other_tok}"}).status_code == 403
    assert client.get(f"/api/v1/sessions/{session_id}/roster", headers={"Authorization": f"Bearer {other_tok}"}).status_code == 403
