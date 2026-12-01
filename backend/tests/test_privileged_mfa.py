"""Prove enrollment, token assurance, and single-use codes through real clients."""

import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
from threading import Barrier
from uuid import uuid4

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr
import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.database import get_db, set_rls_session_context
from app.core.errors import AuthenticationError
from app.core.rate_limiter import SlidingWindowRateLimiter
from app.core.security import hash_password
from app.domain.enums import AuditAction, UserRole
from app.domain.models.academic import Department, User
from app.domain.models.audit import AuditEvent
from app.domain.models.mfa import MfaCredential
from app.main import create_application
from app.schemas.auth import LoginRequest
from app.services import mfa_service
from app.services.auth_service import AuthService

AUTH = "/api/v1/auth"
PASSWORD = "Local-account-test-password"


@pytest.fixture
def mfa_clock(monkeypatch):
    class Clock(datetime):
        current = datetime.now(timezone.utc)

        @classmethod
        def now(cls, tz=None):
            return cls.current.astimezone(tz)

    monkeypatch.setattr(mfa_service, "datetime", Clock)
    monkeypatch.setattr(settings, "AUTH_MFA_ENCRYPTION_KEY", SecretStr(Fernet.generate_key().decode()))
    monkeypatch.setattr(settings, "AUTH_REQUIRE_PRIVILEGED_MFA", False)
    return Clock


def _totp(setup, clock):
    return mfa_service.totp_at_step(base64.b32decode(setup["setup_key"]), int(clock.current.timestamp()) // 30)


def _headers(result):
    return {"Authorization": "Bearer " + result.json()["data"]["access_token"]}


def _reason(result):
    assert result.status_code == 401, result.text
    return result.json()["error"]["reason_code"]


@pytest.fixture
def mfa_client(db_session):
    app = create_application()

    def transaction():
        try:
            yield db_session
            db_session.commit()
        except Exception:
            db_session.rollback()
            raise

    app.dependency_overrides[get_db] = transaction
    app.state.login_account_limiter = SlidingWindowRateLimiter(100, 100)
    app.state.login_ip_limiter = SlidingWindowRateLimiter(100, 100)
    return TestClient(app)


def test_privileged_mfa_enrollment_rotation_and_recovery(mfa_client, mfa_clock, db_session, seed_data, monkeypatch):
    admin = seed_data["admin_user"]
    login = {"email": admin.email, "password": "admin_pass_123"}
    original = mfa_client.post(f"{AUTH}/login", json=login)
    headers = _headers(original)
    assert mfa_client.get(f"{AUTH}/mfa/status", headers=headers).json()["data"] == {
        "available": True, "enrolled": False, "required": False,
    }
    rejected = mfa_client.post(f"{AUTH}/mfa/setup", headers=headers, json={"current_password": "wrong"})
    assert _reason(rejected) == "INVALID_CREDENTIALS"
    response = mfa_client.post(f"{AUTH}/mfa/setup", headers=headers, json={"current_password": login["password"]})
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    setup = response.json()["data"]
    assert setup["authenticator_uri"].startswith("otpauth://totp/")
    row = db_session.get(MfaCredential, admin.id, populate_existing=True)
    assert setup["setup_key"] not in row.encrypted_secret
    confirmation_code = _totp(setup, mfa_clock)
    confirmation = mfa_client.post(f"{AUTH}/mfa/confirm", headers=headers, json={"code": confirmation_code})
    assert confirmation.status_code == 200 and confirmation.headers["cache-control"] == "no-store"
    codes = confirmation.json()["data"]["recovery_codes"]
    assert len(set(codes)) == 8 and all(len(code) == 32 for code in codes)
    row = db_session.get(MfaCredential, admin.id, populate_existing=True)
    assert not set(codes).intersection(row.recovery_hashes)
    assert _reason(mfa_client.get(f"{AUTH}/me", headers=headers)) == "TOKEN_REVOKED"
    assert _reason(mfa_client.post(f"{AUTH}/login", json=login)) == "MFA_CODE_REQUIRED"
    assert _reason(mfa_client.post(f"{AUTH}/login", json={
        **login, "one_time_code": confirmation_code,
    })) == "MFA_CODE_INVALID"

    monkeypatch.setattr(settings, "AUTH_REQUIRE_PRIVILEGED_MFA", True)
    mfa_clock.current += timedelta(seconds=60)
    one_time_code = _totp(setup, mfa_clock)
    signed_in = mfa_client.post(f"{AUTH}/login", json={**login, "one_time_code": one_time_code})
    assert signed_in.status_code == 200, signed_in.text
    headers = _headers(signed_in)
    assert mfa_client.get(f"{AUTH}/me", headers=headers).status_code == 200
    refreshed = mfa_client.post(f"{AUTH}/refresh", headers=headers)
    assert refreshed.status_code == 200
    headers = _headers(refreshed)
    assert mfa_client.get(f"{AUTH}/me", headers=headers).status_code == 200
    assert _reason(mfa_client.post(f"{AUTH}/login", json={
        **login, "one_time_code": one_time_code,
    })) == "MFA_CODE_INVALID"

    assert mfa_client.post(f"{AUTH}/login", json={**login, "one_time_code": codes[0]}).status_code == 200
    assert _reason(mfa_client.post(f"{AUTH}/login", json={
        **login, "one_time_code": codes[0],
    })) == "MFA_CODE_INVALID"
    mfa_clock.current += timedelta(seconds=60)
    replacement = mfa_client.post(f"{AUTH}/mfa/recovery-codes", headers=headers, json={
        "current_password": login["password"], "code": _totp(setup, mfa_clock),
    })
    assert replacement.status_code == 200 and replacement.headers["cache-control"] == "no-store"
    assert _reason(mfa_client.post(f"{AUTH}/login", json={
        **login, "one_time_code": codes[1],
    })) == "MFA_CODE_INVALID"
    assert mfa_client.post(f"{AUTH}/login", json={
        **login, "one_time_code": replacement.json()["data"]["recovery_codes"][0],
    }).status_code == 200
    audit_actions = set(db_session.scalars(select(AuditEvent.action).where(AuditEvent.actor_id == admin.id)))
    assert {AuditAction.MFA_ENROLLED, AuditAction.MFA_RECOVERY_USED, AuditAction.MFA_RECOVERY_REPLACED} <= audit_actions


def test_policy_requires_mfa_for_existing_sessions_and_firebase(mfa_client, mfa_clock, seed_data, monkeypatch):
    admin = seed_data["admin_user"]
    login = {"email": admin.email, "password": "admin_pass_123"}
    admin_headers = _headers(mfa_client.post(f"{AUTH}/login", json=login))
    faculty_headers = _headers(mfa_client.post(f"{AUTH}/login", json={
        "email": seed_data["faculty_user"].email, "password": "faculty_pass_123",
    }))
    assert mfa_client.post(f"{AUTH}/mfa/setup", headers=faculty_headers, json={
        "current_password": "faculty_pass_123",
    }).status_code == 403
    monkeypatch.setattr("app.services.auth_service.verify_firebase_id_token", lambda _: {
        "uid": "verified-test-admin", "email": admin.email, "email_verified": True,
    })
    monkeypatch.setattr(settings, "AUTH_REQUIRE_PRIVILEGED_MFA", True)
    assert _reason(mfa_client.get(f"{AUTH}/me", headers=admin_headers)) == "MFA_SESSION_REQUIRED"
    assert _reason(mfa_client.post(f"{AUTH}/refresh", headers=admin_headers)) == "MFA_SESSION_REQUIRED"
    assert _reason(mfa_client.post(f"{AUTH}/login", json=login)) == "MFA_ENROLLMENT_REQUIRED"
    assert _reason(mfa_client.post(f"{AUTH}/firebase", json={"id_token": "firebase-fixture"})) == "MFA_ENROLLMENT_REQUIRED"
    assert mfa_client.get(f"{AUTH}/me", headers=faculty_headers).status_code == 200


def test_totp_uses_rfc_test_vector():
    assert mfa_service.totp_at_step(b"12345678901234567890", 1) == "287082"


@pytest.mark.parametrize("account_role", [UserRole.SUPER_ADMIN, UserRole.DEVELOPER])
def test_postgresql_restricted_role_one_recovery_code_one_session(mfa_clock, account_role):
    url = os.getenv("TEST_POSTGRES_URL")
    if not url:
        pytest.skip("PostgreSQL integration URL is required")
    engine = create_engine(url)
    sessions = sessionmaker(bind=engine)
    user_id = str(uuid4())
    department_id = str(uuid4())
    email = f"mfa-{user_id}@kucet.ac.in"
    try:
        with sessions.begin() as db:
            db.add(Department(id=department_id, code=department_id[:8], name="MFA integration department"))
            db.add(User(id=user_id, email=email, hashed_password=hash_password(PASSWORD), role=account_role))
        with sessions.begin() as db:
            db.execute(text("SET LOCAL ROLE k2_app"))
            set_rls_session_context(db, user_id=user_id, role=account_role.value)
            user = db.get(User, user_id)
            setup = mfa_service.begin_enrollment(db, user, PASSWORD)
            [recovery_code, *_] = mfa_service.confirm_enrollment(db, user, _totp(setup, mfa_clock), "mfa-pg-test-enroll")
            department = db.get(Department, department_id)
            assert (department is None) == (account_role == UserRole.DEVELOPER)
        with sessions.begin() as db:
            db.execute(text("SET LOCAL ROLE k2_app"))
            set_rls_session_context(db, user_id="unrelated-account", role=UserRole.SUPER_ADMIN.value)
            assert db.get(MfaCredential, user_id) is None
        start = Barrier(2, timeout=10)

        def attempt_sign_in():
            try:
                with sessions.begin() as db:
                    db.execute(text("SET LOCAL ROLE k2_app"))
                    start.wait()
                    return AuthService.authenticate_user(db, LoginRequest(
                        email=email, password=PASSWORD, one_time_code=recovery_code,
                    )).role
            except AuthenticationError as failure:
                return failure.reason_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(attempt_sign_in)
            second = pool.submit(attempt_sign_in)
            assert {first.result(timeout=30), second.result(timeout=30)} == {account_role, "MFA_CODE_INVALID"}
    finally:
        with sessions.begin() as db:
            db.execute(text("DELETE FROM users WHERE id = :user_id"), {"user_id": user_id})
            db.execute(text("DELETE FROM departments WHERE id = :department_id"), {"department_id": department_id})
        engine.dispose()
