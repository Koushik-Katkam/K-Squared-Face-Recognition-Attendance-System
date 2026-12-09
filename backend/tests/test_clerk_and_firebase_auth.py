"""Tests for Clerk (staff/admin/developer) and Firebase (student signup/login) authentication flows."""

import tempfile
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.database import Base, get_db
from app.core.security import hash_password
from app.domain.enums import UserRole
from app.domain.models.academic import Cohort, Department, Faculty, User
from app.domain.models.student import Student
from app.main import create_application
from app.services.clerk_service import ClerkService


@pytest.fixture
def auth_client(monkeypatch):
    temp_db = Path(tempfile.gettempdir()) / f"k2_auth_dual_{uuid.uuid4().hex[:8]}.db"
    engine = create_engine(f"sqlite:///{temp_db.as_posix()}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    monkeypatch.setattr(settings, "AUTH_REQUIRE_PRIVILEGED_MFA", False)
    monkeypatch.setattr(settings, "USE_CLERK_AUTH", True)
    monkeypatch.setattr(settings, "USE_FIREBASE_AUTH", True)
    monkeypatch.setattr(settings, "FIREBASE_PROJECT_ID", "test-firebase-project")
    monkeypatch.setattr(settings, "USE_GOOGLE_AUTH", True)
    monkeypatch.setattr(settings, "GOOGLE_OAUTH_CLIENT_ID", "test-google-oauth-client-id.apps.googleusercontent.com")
    monkeypatch.setattr(settings, "CLERK_PUBLISHABLE_KEY", "pk_test_dGVzdC1rMmZycy5jbGVyay5hY2NvdW50cy5kZXYk")
    monkeypatch.setattr(settings, "CLERK_SECRET_KEY", None)

    with SessionLocal() as db:
        dept_csd = Department(id="dept-csd", code="CSD", name="CSE Data Science")
        dept_it = Department(id="dept-it", code="IT", name="Information Technology")
        cohort_csd = Cohort(id="cohort-csd-26", department_id="dept-csd", name="CSD-A", admission_year=2026, graduation_year=2030, is_active=True)
        db.add_all([dept_csd, dept_it, cohort_csd])
        db.add_all([
            User(id="u-super", email="principal@kucet.ac.in", hashed_password=hash_password("SuperAdminSecretPass123!"), role=UserRole.SUPER_ADMIN, is_active=True),
            User(id="u-admin", email="hod.csd@kucet.ac.in", hashed_password=hash_password("AdminSecretPass12345!"), role=UserRole.ADMIN, department_id="dept-csd", is_active=True),
            User(id="u-dev", email="dev@kucet.ac.in", hashed_password=hash_password("DevSecretPass123456!"), role=UserRole.DEVELOPER, is_active=True),
            User(id="u-stu-existing", email="existing.stu@kucet.ac.in", hashed_password=hash_password("StudentSecretPass1234!"), role=UserRole.STUDENT, department_id="dept-csd", is_active=True),
            Student(id="stu-1", roll_number="24567T0001", full_name="Student One", institutional_email="stu1@kucet.ac.in", cohort_id="cohort-csd-26", is_active=True),
            Student(id="stu-2", roll_number="24567T0002", full_name="Student Two", institutional_email=None, cohort_id="cohort-csd-26", is_active=True),
        ])
        db.commit()

    app = create_application()

    def override_db():
        with SessionLocal() as session:
            try:
                yield session
                session.commit()
            except Exception:
                session.rollback()
                raise

    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as client:
        yield client, SessionLocal, monkeypatch

    engine.dispose()
    if temp_db.exists():
        temp_db.unlink()


def test_auth_providers_public_config_hides_secrets(auth_client):
    client, _, monkeypatch = auth_client
    monkeypatch.setattr(settings, "CLERK_SECRET_KEY", "sk_test_never_leak_secret_12345")
    resp = client.get("/api/v1/auth/providers")
    assert resp.status_code == 200
    body = resp.json()["data"]
    assert body["clerk_enabled"] is True
    assert body["clerk_frontend_api_url"] == "https://test-k2frs.clerk.accounts.dev"
    assert body["firebase_enabled"] is True
    assert body["google_enabled"] is True
    assert body["google_client_id"]
    assert "sk_test_" not in resp.text


def test_clerk_login_maps_roles_and_blocks_students(auth_client):
    client, _, monkeypatch = auth_client
    token_claims = {}

    def fake_verify_clerk(tok: str):
        return token_claims[tok]

    monkeypatch.setattr("app.services.auth_service.verify_clerk_session_token", fake_verify_clerk)

    token_claims["tok-dev"] = {
        "sub": "user_clerk_dev",
        "email": "dev@kucet.ac.in",
        "email_verified": True,
        "token_type": "clerk_session_jwt",
    }
    res = client.post("/api/v1/auth/clerk", json={"session_token": "tok-dev"})
    assert res.status_code == 200, res.text
    assert res.json()["data"]["role"] == "DEVELOPER"
    assert res.json()["data"]["access_token"]

    token_claims["tok-stu"] = {
        "sub": "user_clerk_stu",
        "email": "existing.stu@kucet.ac.in",
        "email_verified": True,
        "token_type": "clerk_session_jwt",
    }
    denied = client.post("/api/v1/auth/clerk", json={"session_token": "tok-stu"})
    assert denied.status_code == 403

    token_claims["tok-unknown"] = {
        "sub": "user_clerk_unknown",
        "email": "stranger@example.com",
        "email_verified": True,
        "token_type": "clerk_session_jwt",
    }
    unreg = client.post("/api/v1/auth/clerk", json={"session_token": "tok-unknown"})
    assert unreg.status_code == 401


def test_super_admin_and_admin_clerk_provisioning_rbac(auth_client):
    client, SessionLocal, monkeypatch = auth_client

    monkeypatch.setattr(
        ClerkService,
        "invite_or_sync_user",
        classmethod(lambda cls, **kw: {"status": "INVITED", "clerk_user_id": None, "invitation_id": "inv_123"}),
    )

    super_tok = client.post("/api/v1/auth/login", json={"email": "principal@kucet.ac.in", "password": "SuperAdminSecretPass123!"}).json()["data"]["access_token"]
    admin_tok = client.post("/api/v1/auth/login", json={"email": "hod.csd@kucet.ac.in", "password": "AdminSecretPass12345!"}).json()["data"]["access_token"]

    # Department ADMIN cannot provision DEVELOPER or another department
    bad_role = client.post(
        "/api/v1/auth/clerk/provision",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"email": "new.dev@kucet.ac.in", "role": "DEVELOPER"},
    )
    assert bad_role.status_code == 403

    bad_dept = client.post(
        "/api/v1/auth/clerk/provision",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"email": "it.fac@kucet.ac.in", "role": "FACULTY", "department_id": "dept-it"},
    )
    assert bad_dept.status_code == 403

    # Department ADMIN can provision FACULTY in own department
    ok_fac = client.post(
        "/api/v1/auth/clerk/provision",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"email": "fac.csd@kucet.ac.in", "role": "FACULTY", "department_id": "dept-csd", "full_name": "Dr. Rao"},
    )
    assert ok_fac.status_code == 201, ok_fac.text
    assert ok_fac.json()["data"]["clerk_status"] == "INVITED"

    # SUPER_ADMIN can provision DEVELOPER and cross-department ADMIN and view directory
    ok_dev = client.post(
        "/api/v1/auth/clerk/provision",
        headers={"Authorization": f"Bearer {super_tok}"},
        json={"email": "lead.dev@kucet.ac.in", "role": "DEVELOPER"},
    )
    assert ok_dev.status_code == 201

    directory = client.get("/api/v1/auth/clerk/directory", headers={"Authorization": f"Bearer {super_tok}"})
    assert directory.status_code == 200
    emails = {e["email"] for e in directory.json()["data"]["entries"]}
    assert {"fac.csd@kucet.ac.in", "lead.dev@kucet.ac.in", "principal@kucet.ac.in"}.issubset(emails)

    with SessionLocal() as db:
        fac = db.scalar(select(Faculty).where(Faculty.full_name == "Dr. Rao"))
        assert fac is not None
        assert fac.department_id == "dept-csd"


def test_firebase_student_signup_matches_email_or_roll_number(auth_client):
    client, _, monkeypatch = auth_client
    fb_claims = {}

    monkeypatch.setattr("app.services.auth_service.verify_firebase_id_token", lambda tok: fb_claims[tok])

    # Match by institutional_email
    fb_claims["fb-stu-1"] = {
        "uid": "fb-uid-1",
        "user_id": "fb-uid-1",
        "email": "stu1@kucet.ac.in",
        "email_verified": True,
        "token_type": "firebase_id_token",
    }
    res1 = client.post("/api/v1/auth/firebase/signup", json={"id_token": "fb-stu-1"})
    assert res1.status_code == 200, res1.text
    assert res1.json()["data"]["role"] == "STUDENT"

    # Match by roll number when student record had no pre-set email
    fb_claims["fb-stu-2"] = {
        "uid": "fb-uid-2",
        "user_id": "fb-uid-2",
        "email": "personal.stu2@gmail.com",
        "email_verified": True,
        "token_type": "firebase_id_token",
    }
    res2 = client.post("/api/v1/auth/firebase/signup", json={"id_token": "fb-stu-2", "roll_number": "24567T0002"})
    assert res2.status_code == 200, res2.text
    assert res2.json()["data"]["role"] == "STUDENT"

    # Prevent claiming an already claimed student record with another Firebase UID
    fb_claims["fb-hijack"] = {
        "uid": "fb-uid-hijack",
        "user_id": "fb-uid-hijack",
        "email": "hijack@gmail.com",
        "email_verified": True,
        "token_type": "firebase_id_token",
    }
    denied = client.post("/api/v1/auth/firebase/signup", json={"id_token": "fb-hijack", "roll_number": "24567T0002"})
    assert denied.status_code == 403


def test_clerk_identifier_validation_blocks_path_traversal(auth_client):
    from app.core.errors import BusinessRuleViolationError

    client, _, monkeypatch = auth_client
    monkeypatch.setattr(settings, "CLERK_SECRET_KEY", "clerk-secret-fixture-for-validation")
    super_tok = client.post("/api/v1/auth/login", json={"email": "principal@kucet.ac.in", "password": "SuperAdminSecretPass123!"}).json()["data"]["access_token"]

    # Direct service boundary must reject traversal / special chars before any HTTP call
    for bad_id in ("../users/abc", "inv_123/../../x", "inv_123?admin=true", "inv%2f123"):
        with pytest.raises(BusinessRuleViolationError):
            ClerkService.revoke_invitation(bad_id)
        with pytest.raises(BusinessRuleViolationError):
            ClerkService.get_clerk_user(bad_id)

    # HTTP route must reject invalid invitation IDs at FastAPI validation
    bad_resp = client.delete(
        "/api/v1/auth/clerk/invitations/inv..evil",
        headers={"Authorization": f"Bearer {super_tok}"},
    )
    assert bad_resp.status_code == 422


def test_clerk_upstream_guards_return_502_and_fail_closed_on_malformed_json(monkeypatch):
    import httpx
    from contextlib import contextmanager
    from app.core.errors import UpstreamServiceError

    monkeypatch.setattr(settings, "CLERK_SECRET_KEY", "clerk-secret-fixture-for-validation")

    class _FakeStreamResp:
        def __init__(self, status_code=200, headers=None, chunks=None):
            self.status_code = status_code
            self.headers = headers or {}
            self._chunks = chunks or [b"[]"]
            self.request = httpx.Request("GET", "https://api.clerk.com/v1/users")

        def iter_raw(self):
            return iter(self._chunks)

    def _patch_client(resp_obj):
        class _FakeClient:
            def __init__(self, *args, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            @contextmanager
            def stream(self, *args, **kwargs):
                yield resp_obj

        monkeypatch.setattr(httpx, "Client", _FakeClient)

    # 1. Compressed response must raise 502 (not 401 session expiration)
    _patch_client(_FakeStreamResp(headers={"content-encoding": "gzip"}))
    with pytest.raises(UpstreamServiceError) as exc_gzip:
        ClerkService._request("GET", "/users")
    assert exc_gzip.value.status_code == 502

    # 2. Oversized response (> 2 MiB) must raise 502 (not 401)
    _patch_client(_FakeStreamResp(chunks=[b"x" * (2 * 1024 * 1024 + 1)]))
    with pytest.raises(UpstreamServiceError) as exc_big:
        ClerkService._request("GET", "/users")
    assert exc_big.value.status_code == 502

    # 3. Malformed JSON must raise 502 rather than returning an empty lookup
    _patch_client(_FakeStreamResp(chunks=[b"{bad json"]))
    with pytest.raises(UpstreamServiceError) as exc_json:
        ClerkService.find_clerk_user_by_email("faculty@kucet.ac.in")
    assert exc_json.value.status_code == 502

    # 4. Valid empty array still cleanly signals absent account
    _patch_client(_FakeStreamResp(chunks=[b"[]"]))
    assert ClerkService.find_clerk_user_by_email("absent@kucet.ac.in") is None


def test_demo_service_preserves_pixel_limit_error_message(monkeypatch):
    import io
    from PIL import Image
    from app.services import demo_service as ds_mod

    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color=(10, 20, 30)).save(buf, format="JPEG")
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", Image.MAX_IMAGE_PIXELS)
    monkeypatch.setattr(ds_mod, "_MAX_DEMO_IMAGE_PIXELS", 1000)
    with pytest.raises(ValueError, match=r"exceeds? safe pixel limit; please resize"):
        ds_mod.DemoService.analyze_demo_photo(image_bytes=buf.getvalue())


def test_google_login_for_staff_and_students(auth_client):
    client, _, monkeypatch = auth_client
    google_claims = {}

    monkeypatch.setattr("app.services.auth_service.verify_google_id_token", lambda tok: google_claims[tok])

    # Unverified Google email must fail closed with 401
    google_claims["g-unverified"] = {"email": "principal@kucet.ac.in", "email_verified": False}
    unverified = client.post("/api/v1/auth/google", json={"id_token": "g-unverified"})
    assert unverified.status_code == 401

    # Existing staff/admin signs in cleanly with 1-tap Google Sign-In
    google_claims["g-admin"] = {"email": "hod.csd@kucet.ac.in", "email_verified": True}
    ok_admin = client.post("/api/v1/auth/google", json={"id_token": "g-admin"})
    assert ok_admin.status_code == 200, ok_admin.text
    assert ok_admin.json()["data"]["role"] == "ADMIN"

    # Student matching institutional email signs in directly without typing roll number
    google_claims["g-stu1"] = {"email": "stu1@kucet.ac.in", "email_verified": True}
    ok_stu1 = client.post("/api/v1/auth/google", json={"id_token": "g-stu1"})
    assert ok_stu1.status_code == 200, ok_stu1.text
    assert ok_stu1.json()["data"]["role"] == "STUDENT"

    # Personal Gmail student without roll number gets 401 USER_NOT_REGISTERED, then succeeds with roll number
    google_claims["g-stu2"] = {"email": "personal.g2@gmail.com", "email_verified": True}
    missing_roll = client.post("/api/v1/auth/google", json={"id_token": "g-stu2"})
    assert missing_roll.status_code == 401
    ok_stu2 = client.post("/api/v1/auth/google", json={"id_token": "g-stu2", "roll_number": "24567T0002"})
    assert ok_stu2.status_code == 200, ok_stu2.text
    assert ok_stu2.json()["data"]["role"] == "STUDENT"


