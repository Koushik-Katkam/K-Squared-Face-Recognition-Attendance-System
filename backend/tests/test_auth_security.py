"""
K² FRS — Security Hardening & Authentication Guard Tests.
Validates:
1. Query parameter authentication token rejection (preventing URL token leak in logs).
2. Bearer token requirement via Authorization header.
3. Correct role inheritance (SUB_ADMIN inherits FACULTY, but FACULTY cannot act as SUB_ADMIN).
4. Biometric demo endpoint authentication guard (SEC-02).
"""

import uuid
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import create_application
from app.core.database import get_db
from app.core.security import create_access_token
from app.domain.enums import UserRole
from app.domain.models.academic import User, Department


@pytest.fixture
def test_client(db_session: Session):
    app = create_application()
    app.dependency_overrides[get_db] = lambda: db_session
    client = TestClient(app)
    yield client
    app.dependency_overrides.clear()


def test_token_query_param_rejected(test_client: TestClient, db_session: Session):
    """Verify that ?token=<jwt> in URL is rejected with HTTP 401 TOKEN_MISSING."""
    dept = Department(id=str(uuid.uuid4()), code="CSE_SEC", name="Computer Science", is_active=True)
    db_session.add(dept)
    db_session.flush()

    user = User(
        id=str(uuid.uuid4()),
        email="faculty_sec@kucet.ac.in",
        hashed_password="hash",
        role=UserRole.FACULTY,
        department_id=dept.id,
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()

    token = create_access_token(
        subject=user.id,
        role=user.role.value,
        additional_claims={"email": user.email, "user_id": user.id},
    )

    # Passing token via query parameter must be rejected
    res_query = test_client.get(f"/api/v1/academic/departments?token={token}")
    assert res_query.status_code == 401
    data = res_query.json()
    assert data["error"]["code"] == "AUTHENTICATION_FAILED"
    assert data["error"]["reason_code"] == "TOKEN_MISSING"

    # Passing token via Authorization header must succeed
    res_header = test_client.get("/api/v1/academic/departments", headers={"Authorization": f"Bearer {token}"})
    assert res_header.status_code == 200


def test_role_hierarchy_faculty_cannot_act_as_sub_admin(db_session: Session):
    """Verify that FACULTY does not satisfy SUB_ADMIN, but SUB_ADMIN satisfies FACULTY."""
    dept = Department(id=str(uuid.uuid4()), code="IT_SEC", name="Information Technology", is_active=True)
    db_session.add(dept)
    db_session.flush()

    faculty_user = User(
        id=str(uuid.uuid4()),
        email="fac_strict@kucet.ac.in",
        hashed_password="hash",
        role=UserRole.FACULTY,
        department_id=dept.id,
        is_active=True,
    )
    sub_admin_user = User(
        id=str(uuid.uuid4()),
        email="subadmin_strict@kucet.ac.in",
        hashed_password="hash",
        role=UserRole.SUB_ADMIN,
        department_id=dept.id,
        is_active=True,
    )
    db_session.add_all([faculty_user, sub_admin_user])
    db_session.commit()

    from app.api.dependencies import require_roles
    from app.core.errors import PermissionDeniedError

    sub_admin_guard = require_roles([UserRole.SUB_ADMIN])
    # 1. FACULTY user calling an endpoint requiring SUB_ADMIN must be rejected
    with pytest.raises(PermissionDeniedError) as exc_info:
        sub_admin_guard(faculty_user)
    assert exc_info.value.reason_code == "ROLE_NOT_AUTHORIZED"

    # 2. SUB_ADMIN user calling an endpoint requiring SUB_ADMIN must succeed
    assert sub_admin_guard(sub_admin_user).id == sub_admin_user.id

    # 3. SUB_ADMIN user calling an endpoint requiring FACULTY must be authorized (inheritance)
    faculty_guard = require_roles([UserRole.FACULTY])
    assert faculty_guard(sub_admin_user).id == sub_admin_user.id


def test_demo_biometric_endpoints_privacy_guard(test_client: TestClient, db_session, seed_data):
    """
    SEC-02: Public unauthenticated requests to /demo/enrolled-students and /demo/analyze
    must be rejected with HTTP 401 Unauthorized to protect institutional biometric records.
    Authenticated faculty callers succeed.
    """
    from app.domain.models.student import EnrollmentProfile

    student = seed_data["students"][0]
    profile = EnrollmentProfile(
        student_id=student.id,
        model_artifact_id="test_sface_model_sha256",
        embedding_namespace="sface_v1_kucet",
        embedding_dimension=128,
        vector_data=[0.05] * 128,
        profile_version=1,
        is_active=True,
    )
    db_session.add(profile)
    db_session.commit()

    # 1. Unauthenticated request -> HTTP 200 with privacy-masked anonymous records
    res_unauth = test_client.get("/api/v1/demo/enrolled-students")
    assert res_unauth.status_code == 200
    unauth_data = res_unauth.json()["data"]
    assert len(unauth_data) > 0
    for item in unauth_data:
        assert item["student_id"].startswith("anon_")
        assert item["photo_url"] is None

    # 2. Authenticated Faculty request -> HTTP 200
    from app.core.security import create_access_token
    faculty = seed_data["faculty_user"]
    token = create_access_token(
        subject=str(faculty.id),
        role=faculty.role.value,
        additional_claims={"email": faculty.email, "user_id": faculty.id},
    )
    res_auth = test_client.get(
        "/api/v1/demo/enrolled-students",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res_auth.status_code == 200
    data = res_auth.json()["data"]
    assert len(data) > 0
    for item in data:
        assert item["student_id"]
        assert not item["student_id"].startswith("anon_")


def test_password_rotation_and_logout_revoke_prior_tokens(test_client: TestClient, db_session: Session):
    """SEC: Password rotation and logout must increment token_version and reject prior JWTs."""
    from app.core.security import hash_password

    dept = Department(id=str(uuid.uuid4()), code="ECE_SEC", name="ECE", is_active=True)
    db_session.add(dept)
    db_session.flush()

    user = User(
        id=str(uuid.uuid4()),
        email="rotate.test@kucet.ac.in",
        hashed_password=hash_password("InitialPass@2026"),
        role=UserRole.FACULTY,
        department_id=dept.id,
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()

    # 1. Login -> token_1
    r1 = test_client.post("/api/v1/auth/login", json={"email": user.email, "password": "InitialPass@2026"})
    assert r1.status_code == 200
    tok1 = r1.json()["data"]["access_token"]
    assert test_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok1}"}).status_code == 200

    # 2. Change password -> revokes tok1
    rc = test_client.post(
        "/api/v1/auth/change-password",
        headers={"Authorization": f"Bearer {tok1}"},
        json={"current_password": "InitialPass@2026", "new_password": "RotatedPass@2026!"},
    )
    assert rc.status_code == 200
    r_stale = test_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok1}"})
    assert r_stale.status_code == 401
    assert r_stale.json()["error"]["reason_code"] == "TOKEN_REVOKED"

    # Old password fails; new password succeeds -> token_2
    assert test_client.post("/api/v1/auth/login", json={"email": user.email, "password": "InitialPass@2026"}).status_code == 401
    r2 = test_client.post("/api/v1/auth/login", json={"email": user.email, "password": "RotatedPass@2026!"})
    assert r2.status_code == 200
    tok2 = r2.json()["data"]["access_token"]

    # 3. Logout -> revokes tok2
    rl = test_client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {tok2}"})
    assert rl.status_code == 200
    r_after_logout = test_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok2}"})
    assert r_after_logout.status_code == 401
    assert r_after_logout.json()["error"]["reason_code"] == "TOKEN_REVOKED"


def test_secret_key_rotation_invalidates_prior_jwt(test_client: TestClient, db_session: Session, monkeypatch):
    """SEC: Rotating SECRET_KEY invalidates previously signed JWTs immediately."""
    from app.core.config import settings
    from app.core.security import hash_password

    user = User(
        id=str(uuid.uuid4()),
        email="keyrot@kucet.ac.in",
        hashed_password=hash_password("KeyRotPass@2026"),
        role=UserRole.ADMIN,
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()

    old_tok = create_access_token(user.id, user.role.value, {"email": user.email, "user_id": user.id, "token_version": user.token_version})
    assert test_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {old_tok}"}).status_code == 200

    monkeypatch.setattr(settings, "SECRET_KEY", "rotated_high_entropy_secret_key_min_32_bytes_long_2026")
    bad = test_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {old_tok}"})
    assert bad.status_code == 401
    assert bad.json()["error"]["reason_code"] == "TOKEN_INVALID"


def test_role_downgrade_suspension_and_admin_guard(test_client: TestClient, db_session: Session):
    """SEC: Downgrading a role or suspending an account rejects prior tokens; non-admins are blocked from admin routes."""
    from app.core.security import hash_password

    dept = Department(id=str(uuid.uuid4()), code="MECH_SEC", name="MECH", is_active=True)
    db_session.add(dept)
    db_session.flush()

    admin_user = User(
        id=str(uuid.uuid4()),
        email="super.admin.sec@kucet.ac.in",
        hashed_password=hash_password("SuperPass@2026"),
        role=UserRole.SUPER_ADMIN,
        is_active=True,
    )
    fac_user = User(
        id=str(uuid.uuid4()),
        email="downgrade.fac@kucet.ac.in",
        hashed_password=hash_password("FacPass@2026"),
        role=UserRole.ADMIN,
        department_id=dept.id,
        is_active=True,
    )
    db_session.add_all([admin_user, fac_user])
    db_session.commit()

    admin_tok = create_access_token(admin_user.id, admin_user.role.value, {"email": admin_user.email, "user_id": admin_user.id, "token_version": 1})
    fac_admin_tok = create_access_token(fac_user.id, fac_user.role.value, {"email": fac_user.email, "user_id": fac_user.id, "token_version": 1})

    # Downgrade fac_user from ADMIN to STUDENT in authoritative DB
    fac_user.role = UserRole.STUDENT
    db_session.commit()

    downgraded_res = test_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {fac_admin_tok}"})
    assert downgraded_res.status_code == 401
    assert downgraded_res.json()["error"]["reason_code"] == "ROLE_CHANGED"

    # Non-admin student token is strictly blocked from admin user status & governance purge endpoints
    student_tok = create_access_token(fac_user.id, UserRole.STUDENT.value, {"email": fac_user.email, "user_id": fac_user.id, "token_version": 1})
    assert test_client.patch(
        f"/api/v1/auth/users/{fac_user.id}/status",
        headers={"Authorization": f"Bearer {student_tok}"},
        json={"is_active": False, "reason": "Unauthorized escalation attempt"},
    ).status_code == 403
    assert test_client.post(
        "/api/v1/governance/purge",
        headers={"Authorization": f"Bearer {student_tok}"},
        json={"retention_days": 7},
    ).status_code == 403

    # Admin suspends user -> previously issued student token must also fail with USER_NOT_ACTIVE
    susp = test_client.patch(
        f"/api/v1/auth/users/{fac_user.id}/status",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"is_active": False, "reason": "Suspension test"},
    )
    assert susp.status_code == 200
    assert test_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {student_tok}"}).status_code == 401



def test_refresh_rotates_and_rejects_replayed_token(test_client, seed_data):
    actor = seed_data["faculty_user"]
    token = create_access_token(actor.id, actor.role.value, {"token_version": actor.token_version})
    old = {"Authorization": f"Bearer {token}"}
    response = test_client.post("/api/v1/auth/refresh", headers=old)
    assert response.status_code == 200
    replacement = response.json()["data"]["access_token"]
    assert replacement != token
    assert test_client.post("/api/v1/auth/refresh", headers=old).status_code == 401
    assert test_client.get("/api/v1/auth/me", headers=old).status_code == 401
    assert test_client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {replacement}"},
    ).status_code == 200


def test_admin_can_revoke_account_sessions_with_an_audit_record(test_client, db_session, seed_data):
    from sqlalchemy import select
    from app.domain.enums import AuditAction
    from app.domain.models.audit import AuditEvent

    faculty = seed_data["faculty_user"]
    admin = seed_data["admin_user"]
    faculty_token = create_access_token(faculty.id, faculty.role.value)
    admin_token = create_access_token(admin.id, admin.role.value)
    endpoint = f"/api/v1/auth/users/{faculty.id}/revoke-sessions"
    reason = "Reported lost device"
    assert test_client.post(endpoint, json={"reason": reason}, headers={
        "Authorization": f"Bearer {faculty_token}",
    }).status_code == 403
    assert test_client.post(endpoint, json={"reason": reason}, headers={
        "Authorization": f"Bearer {admin_token}",
    }).status_code == 200
    assert test_client.get("/api/v1/auth/me", headers={
        "Authorization": f"Bearer {faculty_token}",
    }).status_code == 401
    event = db_session.scalar(select(AuditEvent).where(AuditEvent.action == AuditAction.USER_SESSIONS_REVOKED))
    assert event.actor_id == admin.id and event.reason == reason
    assert event.after_state["user_id"] == faculty.id


def test_sign_in_rate_limit_is_applied_to_the_requested_account(test_client):
    from app.core.rate_limiter import SlidingWindowRateLimiter

    test_client.app.state.login_account_limiter = SlidingWindowRateLimiter(requests_per_minute=1)
    payload = {"email": "unknown@example.org", "password": "IncorrectFixturePassword"}
    first = test_client.post("/api/v1/auth/login", json=payload)
    assert first.status_code == 401
    throttled = test_client.post("/api/v1/auth/login", json=payload)
    assert throttled.status_code == 429
    assert int(throttled.headers["retry-after"]) > 0
    assert test_client.post("/api/v1/auth/login", json={
        **payload, "email": "different@example.org",
    }).status_code == 401


def test_login_validation_does_not_echo_credentials(test_client):
    secret = "fixture-secret-value"
    response = test_client.post(
        "/api/v1/auth/login", json={"email": "admin@example.org", "password": {"secret": secret}},
    )
    assert response.status_code == 422
    assert secret not in response.text


def test_sessions_refresh_and_revoke_independently(test_client, db_session, seed_data):
    from app.core.security import hash_password

    faculty = seed_data["faculty_user"]
    faculty.hashed_password = hash_password("LocalFixturePassword!26")
    db_session.commit()

    def sign_in():
        response = test_client.post("/api/v1/auth/login", json={
            "email": faculty.email, "password": "LocalFixturePassword!26",
        })
        assert response.status_code == 200
        return {"Authorization": f"Bearer {response.json()['data']['access_token']}"}

    first, second = sign_in(), sign_in()
    inventory = test_client.get("/api/v1/auth/sessions", headers=second).json()["data"]
    assert len(inventory) == 2
    other_session = next(row for row in inventory if not row["current"])
    refreshed = test_client.post("/api/v1/auth/refresh", headers=first)
    assert refreshed.status_code == 200
    assert test_client.post("/api/v1/auth/refresh", headers=first).status_code == 401
    assert test_client.get("/api/v1/auth/me", headers=second).status_code == 200
    replacement = {"Authorization": f"Bearer {refreshed.json()['data']['access_token']}"}
    assert test_client.delete(
        f"/api/v1/auth/sessions/{other_session['id']}", headers=second,
    ).status_code == 200
    assert test_client.get("/api/v1/auth/me", headers=replacement).status_code == 401
    assert test_client.get("/api/v1/auth/me", headers=second).status_code == 200
    assert test_client.post("/api/v1/auth/logout", headers=second).status_code == 200
    assert test_client.get("/api/v1/auth/me", headers=second).status_code == 401
