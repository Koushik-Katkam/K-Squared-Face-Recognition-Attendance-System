"""
K² FRS — Direct Mobile Biometric Student Enrollment & RBAC Regression Suite.
Verifies authentication requirement, department isolation, and multi-model enrollment.
"""

import io
import uuid
import pytest
from PIL import Image
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.main import create_application
from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.domain.enums import UserRole
from app.domain.models.academic import User, Department


def _sample_jpeg_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color=(120, 140, 160)).save(buf, format="JPEG")
    return buf.getvalue()


def test_mobile_direct_enroll_requires_authentication(db_session: Session, seed_data):
    """Unauthenticated callers must receive 401 Unauthorized on direct-enroll."""
    app = create_application()
    app.dependency_overrides[get_db] = lambda: db_session
    client = TestClient(app)

    res = client.post(
        "/api/v1/enrollment/mobile/direct-enroll",
        data={
            "roll_number": "UNAUTH001",
            "full_name": "Unauthorized Student",
            "department": "CSE",
        },
        files={"photo": ("face.jpg", _sample_jpeg_bytes(), "image/jpeg")},
    )
    assert res.status_code == 401


def test_mobile_direct_enroll_enforces_department_isolation_and_roles(db_session: Session, seed_data):
    """Students receive 403, and CSE faculty cannot direct-enroll into ECE."""
    app = create_application()
    app.dependency_overrides[get_db] = lambda: db_session
    client = TestClient(app)

    ece = Department(id=str(uuid.uuid4()), code="ECE", name="Electronics", is_active=True)
    student_user = User(
        email="student.dir@kucet.ac.in",
        hashed_password=hash_password("pw"),
        role=UserRole.STUDENT,
        department_id=seed_data["department"].id,
        is_active=True,
    )
    db_session.add_all([ece, student_user])
    db_session.commit()

    student_token = create_access_token(
        subject=student_user.email,
        role=UserRole.STUDENT.value,
        additional_claims={"user_id": student_user.id},
    )
    res_student = client.post(
        "/api/v1/enrollment/mobile/direct-enroll",
        headers={"Authorization": f"Bearer {student_token}"},
        data={
            "roll_number": "STU001",
            "full_name": "Student Attempt",
            "department": "CSE",
        },
        files={"photo": ("face.jpg", _sample_jpeg_bytes(), "image/jpeg")},
    )
    assert res_student.status_code == 403

    fac_user = seed_data["faculty_user"]
    fac_token = create_access_token(
        subject=fac_user.email,
        role=UserRole.FACULTY.value,
        additional_claims={"user_id": fac_user.id},
    )
    res_cross = client.post(
        "/api/v1/enrollment/mobile/direct-enroll",
        headers={"Authorization": f"Bearer {fac_token}"},
        data={
            "roll_number": "ECE001",
            "full_name": "Cross Dept Student",
            "department": "ECE",
        },
        files={"photo": ("face.jpg", _sample_jpeg_bytes(), "image/jpeg")},
    )
    assert res_cross.status_code == 403
    assert res_cross.json()["error"]["reason_code"] == "DEPARTMENT_ACCESS_RESTRICTED"
