"""Tests for end-to-end encrypted bidirectional sync (ECDH-P256 + HKDF-SHA256 + AES-256-GCM)."""

import base64
import json
import os
import tempfile
import uuid
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.database import Base, get_db
from app.core.security import hash_password
from app.domain.enums import UserRole
from app.domain.models.academic import Cohort, Department, User
from app.domain.models.student import EnrollmentProfile, Student
from app.main import create_application


def _seal_client_envelope(
    *,
    key_id: str,
    server_point_b64: str,
    payload: dict,
    aad: str,
) -> dict:
    client_priv = ec.generate_private_key(ec.SECP256R1())
    client_pub_bytes = client_priv.public_key().public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )
    server_pub = ec.EllipticCurvePublicKey.from_encoded_point(
        ec.SECP256R1(), base64.b64decode(server_point_b64)
    )
    shared = client_priv.exchange(ec.ECDH(), server_pub)
    salt = os.urandom(16)
    nonce = os.urandom(12)
    aad_bytes = aad.encode("utf-8")
    aes_key = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        info=b"k2-e2ee-sync-v1|" + aad_bytes,
    ).derive(shared)
    ct = AESGCM(aes_key).encrypt(nonce, json.dumps(payload).encode("utf-8"), aad_bytes)
    return {
        "key_id": key_id,
        "sender_point_b64": base64.b64encode(client_pub_bytes).decode("ascii"),
        "salt_b64": base64.b64encode(salt).decode("ascii"),
        "nonce_b64": base64.b64encode(nonce).decode("ascii"),
        "ciphertext_b64": base64.b64encode(ct).decode("ascii"),
        "aad": aad,
    }


def _open_server_envelope(*, client_priv: ec.EllipticCurvePrivateKey, env: dict) -> dict:
    server_pub = ec.EllipticCurvePublicKey.from_encoded_point(
        ec.SECP256R1(), base64.b64decode(env["sender_point_b64"])
    )
    shared = client_priv.exchange(ec.ECDH(), server_pub)
    salt = base64.b64decode(env["salt_b64"])
    nonce = base64.b64decode(env["nonce_b64"])
    ct = base64.b64decode(env["ciphertext_b64"])
    aad_bytes = env["aad"].encode("utf-8")
    aes_key = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        info=b"k2-e2ee-sync-v1|" + aad_bytes,
    ).derive(shared)
    pt = AESGCM(aes_key).decrypt(nonce, ct, aad_bytes)
    return json.loads(pt.decode("utf-8"))


@pytest.fixture
def sync_client(monkeypatch):
    temp_db = Path(tempfile.gettempdir()) / f"k2_sync_e2ee_{uuid.uuid4().hex[:8]}.db"
    engine = create_engine(f"sqlite:///{temp_db.as_posix()}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    monkeypatch.setattr(settings, "AUTH_REQUIRE_PRIVILEGED_MFA", False)

    with SessionLocal() as db:
        dept_csd = Department(id="dept-csd", code="CSD", name="CSD")
        dept_ece = Department(id="dept-ece", code="ECE", name="ECE")
        cohort_csd = Cohort(id="cohort-csd-26", department_id="dept-csd", name="2026-2030", admission_year=2026, graduation_year=2030, is_active=True)
        cohort_ece = Cohort(id="cohort-ece-26", department_id="dept-ece", name="2026-2030", admission_year=2026, graduation_year=2030, is_active=True)
        db.add_all([dept_csd, dept_ece, cohort_csd, cohort_ece])
        db.add_all([
            User(id="u-admin-csd", email="admin.csd@college.edu", hashed_password=hash_password("AdminPassSecret123!"), role=UserRole.ADMIN, department_id="dept-csd", is_active=True),
            User(id="u-fac-csd", email="fac.csd@college.edu", hashed_password=hash_password("SyncPassSecret123!"), role=UserRole.FACULTY, department_id="dept-csd", is_active=True),
            User(id="u-stu", email="stu@college.edu", hashed_password=hash_password("StudentPassSecret123!"), role=UserRole.STUDENT, department_id="dept-csd", is_active=True),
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
        yield client, SessionLocal

    engine.dispose()
    if temp_db.exists():
        temp_db.unlink()


def test_encrypted_sync_rejects_unauth_student_and_tampered_ciphertext(sync_client):
    client, _ = sync_client

    # Unauthenticated calls must fail closed
    assert client.get("/api/v1/sync/key").status_code == 401
    assert client.post("/api/v1/sync/students/pull", json={"client_point_b64": "A" * 88}).status_code == 401

    # Students must receive 403
    stu_tok = client.post("/api/v1/auth/login", json={"email": "stu@college.edu", "password": "StudentPassSecret123!"}).json()["data"]["access_token"]
    assert client.get("/api/v1/sync/key", headers={"Authorization": f"Bearer {stu_tok}"}).status_code == 403

    fac_tok = client.post("/api/v1/auth/login", json={"email": "fac.csd@college.edu", "password": "SyncPassSecret123!"}).json()["data"]["access_token"]
    key_desc = client.get("/api/v1/sync/key", headers={"Authorization": f"Bearer {fac_tok}"}).json()["data"]

    env = _seal_client_envelope(
        key_id=key_desc["key_id"],
        server_point_b64=key_desc["public_key_point_b64"],
        payload={"operations": []},
        aad="sync-push:u-fac-csd",
    )
    # Tampered AAD or flipped ciphertext byte must be rejected
    bad_aad = {**env, "aad": "sync-push:other-user"}
    assert client.post("/api/v1/sync/students/push", headers={"Authorization": f"Bearer {fac_tok}"}, json=bad_aad).status_code == 400

    raw_ct = bytearray(base64.b64decode(env["ciphertext_b64"]))
    raw_ct[0] ^= 0xFF
    bad_ct = {**env, "ciphertext_b64": base64.b64encode(bytes(raw_ct)).decode("ascii")}
    assert client.post("/api/v1/sync/students/push", headers={"Authorization": f"Bearer {fac_tok}"}, json=bad_ct).status_code == 400


def _make_jpeg_b64(width: int = 480, height: int = 640, color: tuple[int, int, int] = (40, 90, 140)) -> str:
    import io
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (width, height), color=color).save(buf, format="JPEG", quality=92)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _pull_decrypted_bundle(
    client: TestClient,
    headers: dict,
    since_cursor: str | None = None,
    metadata_only: bool = False,
) -> tuple[dict, str]:
    eph_priv = ec.generate_private_key(ec.SECP256R1())
    eph_pub_b64 = base64.b64encode(
        eph_priv.public_key().public_bytes(encoding=serialization.Encoding.X962, format=serialization.PublicFormat.UncompressedPoint)
    ).decode("ascii")
    payload: dict = {"client_point_b64": eph_pub_b64}
    if since_cursor is not None:
        payload["since_cursor"] = since_cursor
    if metadata_only:
        payload["metadata_only"] = True
    pull_res = client.post("/api/v1/sync/students/pull", headers=headers, json=payload)
    assert pull_res.status_code == 200, pull_res.text
    return _open_server_envelope(client_priv=eph_priv, env=pull_res.json()["data"]), pull_res.text


def _unit_vec(dim: int, idx: int = 0) -> list[float]:
    vec = [0.0] * dim
    vec[idx] = 1.0
    return vec


def test_bidirectional_e2ee_push_upsert_delete_and_pull_convergence(sync_client):
    from app.services.consent_service import record_consent

    client, SessionLocal = sync_client
    fac_tok = client.post("/api/v1/auth/login", json={"email": "fac.csd@college.edu", "password": "SyncPassSecret123!"}).json()["data"]["access_token"]
    fac_headers = {"Authorization": f"Bearer {fac_tok}"}
    admin_tok = client.post("/api/v1/auth/login", json={"email": "admin.csd@college.edu", "password": "AdminPassSecret123!"}).json()["data"]["access_token"]
    headers = {"Authorization": f"Bearer {admin_tok}"}
    key_desc = client.get("/api/v1/sync/key", headers=headers).json()["data"]

    # 1. Cross-department push from CSD faculty to ECE must be rejected (403)
    ece_env = _seal_client_envelope(
        key_id=key_desc["key_id"],
        server_point_b64=key_desc["public_key_point_b64"],
        payload={
            "operations": [
                {"op_id": "op-cross-1", "action": "UPSERT", "roll_number": "ROLL999", "full_name": "Other Dept", "department": "ECE"}
            ]
        },
        aad="sync-push:u-fac-csd",
    )
    assert client.post("/api/v1/sync/students/push", headers=fac_headers, json=ece_env).status_code == 403

    # 2. Admin / enrollment officer upserts student metadata + consent + server-verified profile
    push_env = _seal_client_envelope(
        key_id=key_desc["key_id"],
        server_point_b64=key_desc["public_key_point_b64"],
        payload={
            "operations": [
                {
                    "op_id": "op-1",
                    "action": "UPSERT",
                    "roll_number": "ROLL001",
                    "full_name": "Aarav Rao",
                    "department": "CSD",
                    "academic_year": "2026-2030",
                    "embeddings": {"mobilefacenet_512d_v1": _unit_vec(512)},
                }
            ]
        },
        aad="sync-push:u-admin-csd",
    )
    ack = client.post("/api/v1/sync/students/push", headers=headers, json=push_env)
    assert ack.status_code == 200, ack.text
    assert ack.json()["data"]["applied_op_ids"] == ["op-1"]

    # Without verified consent, no EnrollmentProfile is created; once consented, device vectors remain quarantined until verified.
    with SessionLocal() as db:
        stu = db.scalar(select(Student).where(Student.roll_number == "ROLL001"))
        assert stu is not None
        assert db.scalar(select(EnrollmentProfile).where(EnrollmentProfile.student_id == stu.id)) is None
        record_consent(db, stu.id, granted=True, actor_id="u-admin-csd", source="enrollment_portal")
        db.add(
            EnrollmentProfile(
                student_id=stu.id,
                model_artifact_id="9cc6e4a75f0e2bf0b1aed94578f144d15175f357bdc05e815e5c4a02b319eb4f",
                embedding_namespace="mobilefacenet_512d_v1",
                embedding_dimension=512,
                provenance_verified=True,
                vector_data=_unit_vec(512),
                is_active=True,
            )
        )
        db.commit()

    # 3. Faculty & Admin pull encrypted delta -> confirm consented verified student & vector arrived
    bundle, pull_raw = _pull_decrypted_bundle(client, fac_headers)
    assert "Aarav Rao" not in pull_raw
    assert "ROLL001" not in pull_raw
    assert len(bundle["upserts"]) == 1
    assert bundle["upserts"][0]["roll_number"] == "ROLL001"
    assert bundle["upserts"][0]["embeddings"]["mobilefacenet_512d_v1"] == _unit_vec(512)

    # 4. Enrollment officer pushes DELETE -> server soft-deactivates -> subsequent pull exposes tombstone
    del_env = _seal_client_envelope(
        key_id=key_desc["key_id"],
        server_point_b64=key_desc["public_key_point_b64"],
        payload={"operations": [{"op_id": "op-del-1", "action": "DELETE", "roll_number": "ROLL001"}]},
        aad="sync-push:u-admin-csd",
    )
    del_ack = client.post("/api/v1/sync/students/push", headers=headers, json=del_env)
    assert del_ack.status_code == 200
    assert del_ack.json()["data"]["applied_op_ids"] == ["op-del-1"]

    with SessionLocal() as db:
        stu = db.scalar(select(Student).where(Student.roll_number == "ROLL001"))
        assert stu is not None and stu.is_active is False
        prof = db.scalar(select(EnrollmentProfile).where(EnrollmentProfile.student_id == stu.id))
        assert prof is not None and prof.is_active is False

    bundle2, _ = _pull_decrypted_bundle(client, headers)
    assert bundle2["upserts"] == []
    assert bundle2["deletes"][0]["roll_number"] == "ROLL001"


def test_pull_marks_deleted_portrait_tombstone_and_normalizes_pull_jpeg(sync_client):
    from app.domain.enums import EnrollmentSubmissionStatus
    from app.domain.models.student import EnrollmentSubmission
    from app.services.sync_service import _normalize_pull_portrait_jpeg
    from PIL import Image
    import io

    # Verify _normalize_pull_portrait_jpeg scales large images to <=720px crisp JPEG
    img_buf = io.BytesIO()
    Image.new("RGB", (1400, 2000), color=(40, 90, 140)).save(img_buf, format="JPEG", quality=95)
    data_url = _normalize_pull_portrait_jpeg(img_buf.getvalue())
    assert data_url is not None and data_url.startswith("data:image/jpeg;base64,")
    out_bytes = base64.b64decode(data_url.split(",", 1)[1])
    with Image.open(io.BytesIO(out_bytes)) as out_im:
        assert max(out_im.width, out_im.height) == 720

    client, SessionLocal = sync_client
    fac_tok = client.post("/api/v1/auth/login", json={"email": "fac.csd@college.edu", "password": "SyncPassSecret123!"}).json()["data"]["access_token"]
    headers = {"Authorization": f"Bearer {fac_tok}"}
    key_desc = client.get("/api/v1/sync/key", headers=headers).json()["data"]

    push_env = _seal_client_envelope(
        key_id=key_desc["key_id"],
        server_point_b64=key_desc["public_key_point_b64"],
        payload={
            "operations": [
                {"op_id": "op-delp-1", "action": "UPSERT", "roll_number": "ROLL002", "full_name": "Portrait Deleted Student", "department": "CSD"}
            ]
        },
        aad="sync-push:u-fac-csd",
    )
    assert client.post("/api/v1/sync/students/push", headers=headers, json=push_env).status_code == 200

    with SessionLocal() as db:
        stu = db.scalar(select(Student).where(Student.roll_number == "ROLL002"))
        db.add(
            EnrollmentSubmission(
                id="sub-del-2",
                roll_number="ROLL002",
                full_name="Portrait Deleted Student",
                institutional_email="roll002@student.local",
                department="CSD",
                academic_year="2026-2030",
                cohort_id=stu.cohort_id,
                photo_storage_path="[DELETED]",
                photo_sha256="deadbeef",
                photo_mime="image/jpeg",
                status=EnrollmentSubmissionStatus.RECAPTURE_REQUIRED,
                consent_acknowledged=True,
                consent_revision=1,
            )
        )
        db.commit()

    bundle, _ = _pull_decrypted_bundle(client, headers)
    target = next(u for u in bundle["upserts"] if u["roll_number"] == "ROLL002")
    assert target["portrait_deleted"] is True
    assert target["portrait_base64"] is None


def test_sync_status_summary_thresholds_for_silent_vs_prompt(sync_client):
    client, _ = sync_client
    fac_tok = client.post("/api/v1/auth/login", json={"email": "fac.csd@college.edu", "password": "SyncPassSecret123!"}).json()["data"]["access_token"]
    headers = {"Authorization": f"Bearer {fac_tok}"}
    key_desc = client.get("/api/v1/sync/key", headers=headers).json()["data"]

    # Push 2 small changes -> requires_prompt must be False (silent sync)
    small_env = _seal_client_envelope(
        key_id=key_desc["key_id"],
        server_point_b64=key_desc["public_key_point_b64"],
        payload={
            "operations": [
                {"op_id": f"op-s-{i}", "action": "UPSERT", "roll_number": f"ROLLS{i}", "full_name": f"Student {i}", "department": "CSD"}
                for i in range(2)
            ]
        },
        aad="sync-push:u-fac-csd",
    )
    ack_small = client.post("/api/v1/sync/students/push", headers=headers, json=small_env).json()["data"]
    st_small = client.get("/api/v1/sync/students/status", headers=headers).json()["data"]
    assert st_small["pending_changes"] == 2
    assert st_small["requires_prompt"] is False

    # Check delta since server cursor -> 0 pending
    st_zero = client.get("/api/v1/sync/students/status", params={"since_cursor": ack_small["server_cursor"]}, headers=headers).json()["data"]
    assert st_zero["pending_changes"] == 0
    assert st_zero["requires_prompt"] is False

    # Push 9 more -> > 8 updates triggers big-update prompt
    big_env = _seal_client_envelope(
        key_id=key_desc["key_id"],
        server_point_b64=key_desc["public_key_point_b64"],
        payload={
            "operations": [
                {"op_id": f"op-b-{i}", "action": "UPSERT", "roll_number": f"ROLLB{i}", "full_name": f"Big {i}", "department": "CSD"}
                for i in range(9)
            ]
        },
        aad="sync-push:u-fac-csd",
    )
    assert client.post("/api/v1/sync/students/push", headers=headers, json=big_env).status_code == 200
    st_big = client.get("/api/v1/sync/students/status", headers=headers).json()["data"]
    assert st_big["pending_changes"] == 11
    assert st_big["requires_prompt"] is True


def test_developer_role_can_sync_and_subscribe_global_sync_but_not_sessions(sync_client):
    from app.domain.enums import UserRole
    from app.domain.models.academic import User

    client, SessionLocal = sync_client
    with SessionLocal() as db:
        db.add(
            User(
                id="u-dev-sync",
                email="dev@college.edu",
                hashed_password=hash_password("DevPassSecret123!"),
                role=UserRole.DEVELOPER,
                is_active=True,
            )
        )
        db.commit()

    dev_tok = client.post("/api/v1/auth/login", json={"email": "dev@college.edu", "password": "DevPassSecret123!"}).json()["data"]["access_token"]
    headers = {"Authorization": f"Bearer {dev_tok}"}

    assert client.get("/api/v1/sync/key", headers=headers).status_code == 200
    assert client.get("/api/v1/sync/students/status", headers=headers).status_code == 200
    assert client.post("/api/v1/events/ticket", headers=headers, json={"channels": ["global:sync"]}).status_code == 200
    assert client.post("/api/v1/events/ticket", headers=headers, json={"channels": ["session:fake-1"]}).status_code == 403


def test_stale_device_push_never_revives_deleted_portrait_without_explicit_flag(sync_client):
    from app.domain.enums import EnrollmentSubmissionStatus
    from app.domain.models.student import EnrollmentSubmission
    from app.services.consent_service import record_consent
    from PIL import Image
    import io

    client, SessionLocal = sync_client
    admin_tok = client.post("/api/v1/auth/login", json={"email": "admin.csd@college.edu", "password": "AdminPassSecret123!"}).json()["data"]["access_token"]
    headers = {"Authorization": f"Bearer {admin_tok}"}
    key_desc = client.get("/api/v1/sync/key", headers=headers).json()["data"]

    seed_env = _seal_client_envelope(
        key_id=key_desc["key_id"],
        server_point_b64=key_desc["public_key_point_b64"],
        payload={
            "operations": [
                {"op_id": "op-rev-1", "action": "UPSERT", "roll_number": "ROLLDEL", "full_name": "Deleted Photo Student", "department": "CSD"}
            ]
        },
        aad="sync-push:u-admin-csd",
    )
    assert client.post("/api/v1/sync/students/push", headers=headers, json=seed_env).status_code == 200

    with SessionLocal() as db:
        stu = db.scalar(select(Student).where(Student.roll_number == "ROLLDEL"))
        record_consent(db, stu.id, granted=True, actor_id="u-admin-csd", source="portal")
        db.add(
            EnrollmentSubmission(
                id="sub-del-guard",
                roll_number="ROLLDEL",
                full_name="Deleted Photo Student",
                institutional_email="rolldel@student.local",
                department="CSD",
                academic_year="2026-2030",
                cohort_id=stu.cohort_id,
                photo_storage_path="[DELETED]",
                photo_sha256="deadbeef",
                photo_mime="image/jpeg",
                status=EnrollmentSubmissionStatus.RECAPTURE_REQUIRED,
                consent_acknowledged=True,
                consent_revision=1,
            )
        )
        db.commit()

    buf = io.BytesIO()
    Image.new("RGB", (200, 200), color=(20, 40, 60)).save(buf, format="JPEG")
    tiny_b64 = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

    stale_push = _seal_client_envelope(
        key_id=key_desc["key_id"],
        server_point_b64=key_desc["public_key_point_b64"],
        payload={
            "operations": [
                {
                    "op_id": "op-rev-2",
                    "action": "UPSERT",
                    "roll_number": "ROLLDEL",
                    "full_name": "Deleted Photo Student",
                    "department": "CSD",
                    "portrait_base64": tiny_b64,
                }
            ]
        },
        aad="sync-push:u-admin-csd",
    )
    assert client.post("/api/v1/sync/students/push", headers=headers, json=stale_push).status_code == 200

    with SessionLocal() as db:
        sub = db.scalar(select(EnrollmentSubmission).where(EnrollmentSubmission.roll_number == "ROLLDEL"))
        assert sub is not None and sub.photo_storage_path == "[DELETED]"

    # Explicit new upload from Enrollment Officer MUST restore photo + approved status over [DELETED]
    explicit_push = _seal_client_envelope(
        key_id=key_desc["key_id"],
        server_point_b64=key_desc["public_key_point_b64"],
        payload={
            "operations": [
                {
                    "op_id": "op-rev-3",
                    "action": "UPSERT",
                    "roll_number": "ROLLDEL",
                    "full_name": "Deleted Photo Student",
                    "department": "CSD",
                    "portrait_base64": tiny_b64,
                    "explicit_photo_upload": True,
                    "embeddings": {"mobilefacenet_512d_v1": _unit_vec(512)},
                }
            ]
        },
        aad="sync-push:u-admin-csd",
    )
    assert client.post("/api/v1/sync/students/push", headers=headers, json=explicit_push).status_code == 200
    with SessionLocal() as db:
        sub2 = db.scalar(select(EnrollmentSubmission).where(EnrollmentSubmission.roll_number == "ROLLDEL"))
        assert sub2 is not None and sub2.photo_storage_path != "[DELETED]"
        assert sub2.status == EnrollmentSubmissionStatus.APPROVED


def test_sync_infers_batch_cohort_from_roll_prefix(sync_client):
    client, SessionLocal = sync_client
    with SessionLocal() as db:
        dept = Department(id="dept-cse", code="CSE", name="CSE", is_active=True)
        # Deliberately create 2026 legacy cohort BEFORE 2028 third-year cohort
        c26 = Cohort(id="coh-26", department_id="dept-cse", name="B.Tech CSE Class of 2026 (Final Year IV/IV)", admission_year=2022, graduation_year=2026, is_active=True)
        c27 = Cohort(id="coh-27", department_id="dept-cse", name="B.Tech CSE Class of 2027 (Fourth Year IV/IV)", admission_year=2023, graduation_year=2027, is_active=True)
        c28 = Cohort(id="coh-28", department_id="dept-cse", name="B.Tech CSE Class of 2028 (3rd Year III/IV)", admission_year=2024, graduation_year=2028, is_active=True)
        c29 = Cohort(id="coh-29", department_id="dept-cse", name="B.Tech CSE Class of 2029 (Second Year II/IV)", admission_year=2025, graduation_year=2029, is_active=True)
        c30 = Cohort(id="coh-30", department_id="dept-cse", name="B.Tech CSE Class of 2030 (First Year I/IV)", admission_year=2026, graduation_year=2030, is_active=True)
        dev = User(
            id="u-dev-batch",
            email="dev.batch@college.edu",
            hashed_password=hash_password("DevPassSecret123!"),
            role=UserRole.DEVELOPER,
            is_active=True,
        )
        db.add_all([dept, c26, c27, c28, c29, c30, dev])
        db.commit()

    dev_tok = client.post("/api/v1/auth/login", json={"email": "dev.batch@college.edu", "password": "DevPassSecret123!"}).json()["data"]["access_token"]
    headers = {"Authorization": f"Bearer {dev_tok}"}
    key_desc = client.get("/api/v1/sync/key", headers=headers).json()["data"]

    env = _seal_client_envelope(
        key_id=key_desc["key_id"],
        server_point_b64=key_desc["public_key_point_b64"],
        payload={
            "operations": [
                {"op_id": "b-1", "action": "UPSERT", "roll_number": "26567T0001", "full_name": "First Yr", "department": "CSE", "academic_year": "ALL"},
                {"op_id": "b-2", "action": "UPSERT", "roll_number": "25567T0002", "full_name": "Second Yr A", "department": "CSE", "academic_year": "ALL"},
                {"op_id": "b-2b", "action": "UPSERT", "roll_number": "25657T0003", "full_name": "Second Yr B", "department": "CSE", "academic_year": "ALL"},
                {"op_id": "b-3", "action": "UPSERT", "roll_number": "24567T0906", "full_name": "Third Yr", "department": "CSE", "academic_year": "ALL"},
                {"op_id": "b-4", "action": "UPSERT", "roll_number": "23567T0004", "full_name": "Final Yr", "department": "CSE", "academic_year": "ALL"},
            ]
        },
        aad="sync-push:u-dev-batch",
    )
    res = client.post("/api/v1/sync/students/push", headers=headers, json=env)
    assert res.status_code == 200, res.text

    with SessionLocal() as db:
        by_roll = {s.roll_number: s.cohort_id for s in db.scalars(select(Student)).all()}
        assert by_roll["26567T0001"] == "coh-30"
        assert by_roll["25567T0002"] == "coh-29"
        assert by_roll["25657T0003"] == "coh-29"
        assert by_roll["24567T0906"] == "coh-28"
        assert by_roll["23567T0004"] == "coh-27"


def test_sync_infers_all_kucet_branches_and_lateral_entries(sync_client):
    client, SessionLocal = sync_client
    with SessionLocal() as db:
        all_depts = ["CSE", "ECE", "EEE", "MECH", "IT", "CIVIL", "CSD"]
        dept_ids: dict[str, str] = {}
        for d in all_depts:
            existing = db.scalar(select(Department).where(Department.code == d))
            if existing is None:
                did = f"dept-{d.lower()}"
                db.add(Department(id=did, code=d, name=d, is_active=True))
                dept_ids[d] = did
            else:
                dept_ids[d] = existing.id
        db.flush()
        for d in all_depts:
            did = dept_ids[d]
            db.add(Cohort(id=f"c28-{d.lower()}", department_id=did, name=f"B.Tech {d} Class of 2028 (3rd Year III/IV)", admission_year=2024, graduation_year=2028, is_active=True))
            db.add(Cohort(id=f"c27-{d.lower()}", department_id=did, name=f"B.Tech {d} Class of 2027 (Fourth Year IV/IV)", admission_year=2023, graduation_year=2027, is_active=True))
            db.add(Cohort(id=f"c29-{d.lower()}", department_id=did, name=f"B.Tech {d} Class of 2029 (Second Year II/IV)", admission_year=2025, graduation_year=2029, is_active=True))
        db.add(User(
            id="u-dev-branches",
            email="dev.branches@college.edu",
            hashed_password=hash_password("DevPassSecret123!"),
            role=UserRole.DEVELOPER,
            is_active=True,
        ))
        db.commit()

    dev_tok = client.post("/api/v1/auth/login", json={"email": "dev.branches@college.edu", "password": "DevPassSecret123!"}).json()["data"]["access_token"]
    headers = {"Authorization": f"Bearer {dev_tok}"}
    key_desc = client.get("/api/v1/sync/key", headers=headers).json()["data"]

    env = _seal_client_envelope(
        key_id=key_desc["key_id"],
        server_point_b64=key_desc["public_key_point_b64"],
        payload={
            "operations": [
                {"op_id": "br-cse", "action": "UPSERT", "roll_number": "24567T0901", "full_name": "Reg CSE", "department": "ALL", "academic_year": "ALL"},
                {"op_id": "br-ece", "action": "UPSERT", "roll_number": "24567T1501", "full_name": "Reg ECE", "department": "ALL", "academic_year": "ALL"},
                {"op_id": "br-eee", "action": "UPSERT", "roll_number": "24567T1201", "full_name": "Reg EEE", "department": "ALL", "academic_year": "ALL"},
                {"op_id": "br-mech", "action": "UPSERT", "roll_number": "24567T0301", "full_name": "Reg MECH", "department": "ALL", "academic_year": "ALL"},
                {"op_id": "br-it", "action": "UPSERT", "roll_number": "24567T1801", "full_name": "Reg IT", "department": "ALL", "academic_year": "ALL"},
                {"op_id": "br-civil", "action": "UPSERT", "roll_number": "24567T0001", "full_name": "Reg CIVIL", "department": "ALL", "academic_year": "ALL"},
                {"op_id": "br-csd", "action": "UPSERT", "roll_number": "24567T3001", "full_name": "Reg CSD", "department": "ALL", "academic_year": "ALL"},
                {"op_id": "lat-3", "action": "UPSERT", "roll_number": "255673069L", "full_name": "Lat CSD 3rdYr", "department": "ALL", "academic_year": "ALL"},
                {"op_id": "lat-4", "action": "UPSERT", "roll_number": "245670969L", "full_name": "Lat CSE FinalYr", "department": "ALL", "academic_year": "ALL"},
                {"op_id": "lat-2", "action": "UPSERT", "roll_number": "265671502L", "full_name": "Lat ECE 2ndYr", "department": "ALL", "academic_year": "ALL"},
            ]
        },
        aad="sync-push:u-dev-branches",
    )
    res = client.post("/api/v1/sync/students/push", headers=headers, json=env)
    assert res.status_code == 200, res.text

    with SessionLocal() as db:
        by_roll = {s.roll_number: s.cohort_id for s in db.scalars(select(Student)).all()}
        assert by_roll["24567T0901"] == "c28-cse"
        assert by_roll["24567T1501"] == "c28-ece"
        assert by_roll["24567T1201"] == "c28-eee"
        assert by_roll["24567T0301"] == "c28-mech"
        assert by_roll["24567T1801"] == "c28-it"
        assert by_roll["24567T0001"] == "c28-civil"
        assert by_roll["24567T3001"] == "c28-csd"
        assert by_roll["255673069L"] == "c28-csd"
        assert by_roll["245670969L"] == "c27-cse"
        assert by_roll["265671502L"] == "c29-ece"


def test_clear_portrait_disables_embeddings_and_pull_respects_revoked_consent(sync_client, monkeypatch):
    from app.domain.enums import EnrollmentSubmissionStatus
    from app.domain.models.student import BiometricConsentRevision, EnrollmentSubmission
    from app.services.consent_service import record_consent
    from app.services.storage_service import CloudinaryStorageService

    client, SessionLocal = sync_client
    admin_tok = client.post("/api/v1/auth/login", json={"email": "admin.csd@college.edu", "password": "AdminPassSecret123!"}).json()["data"]["access_token"]
    headers = {"Authorization": f"Bearer {admin_tok}"}
    key_desc = client.get("/api/v1/sync/key", headers=headers).json()["data"]

    uploaded_urls: list[str] = []
    monkeypatch.setattr(
        CloudinaryStorageService,
        "upload_enrollment_portrait",
        lambda file_bytes, roll_number: (uploaded_urls.append(f"https://res.cloudinary.com/demo/{roll_number}.jpg") or uploaded_urls[-1]),
    )
    monkeypatch.setattr(CloudinaryStorageService, "delete_image", lambda _url: True)

    # Create student + active consent + verified active profile so clear_portrait deactivates & queues physical deletion.
    seed_meta_env = _seal_client_envelope(
        key_id=key_desc["key_id"],
        server_point_b64=key_desc["public_key_point_b64"],
        payload={
            "operations": [
                {"op_id": "op-seed-meta", "action": "UPSERT", "roll_number": "26567T3091", "full_name": "Cleared Portrait Student", "department": "CSD"}
            ]
        },
        aad="sync-push:u-admin-csd",
    )
    assert client.post("/api/v1/sync/students/push", headers=headers, json=seed_meta_env).status_code == 200
    with SessionLocal() as db:
        stu = db.scalar(select(Student).where(Student.roll_number == "26567T3091"))
        record_consent(db, stu.id, granted=True, actor_id="u-admin-csd", source="portal")
        db.commit()

    seed_env = _seal_client_envelope(
        key_id=key_desc["key_id"],
        server_point_b64=key_desc["public_key_point_b64"],
        payload={
            "operations": [
                {
                    "op_id": "op-seed-active-profile",
                    "action": "UPSERT",
                    "roll_number": "26567T3091",
                    "full_name": "Cleared Portrait Student",
                    "department": "CSD",
                    "portrait_base64": _make_jpeg_b64(480, 640, (60, 120, 180)),
                    "explicit_photo_upload": True,
                    "embeddings": {"sface_128d_v1": _unit_vec(128)},
                }
            ]
        },
        aad="sync-push:u-admin-csd",
    )
    assert client.post("/api/v1/sync/students/push", headers=headers, json=seed_env).status_code == 200

    with SessionLocal() as db:
        seeded_student = db.scalar(select(Student).where(Student.roll_number == "26567T3091"))
        assert seeded_student is not None
        active_seeded = db.scalars(
            select(EnrollmentProfile).where(EnrollmentProfile.student_id == seeded_student.id)
        ).all()
        assert len(active_seeded) >= 1
        seeded_profile_ids = [p.id for p in active_seeded]

    # Push clear_portrait with empty string & stale embeddings: must deactivate existing profile and confirm durable purge.
    push_env = _seal_client_envelope(
        key_id=key_desc["key_id"],
        server_point_b64=key_desc["public_key_point_b64"],
        payload={
            "operations": [
                {
                    "op_id": "op-clear-with-emb",
                    "action": "UPSERT",
                    "roll_number": "26567T3091",
                    "full_name": "Cleared Portrait Student",
                    "department": "CSD",
                    "portrait_base64": "",
                    "clear_portrait": True,
                    "embeddings": {"sface_128d_v1": _unit_vec(128, 1)},
                },
                {
                    "op_id": "op-revoked-consent",
                    "action": "UPSERT",
                    "roll_number": "26567T3092",
                    "full_name": "Revoked Consent Student",
                    "department": "CSD",
                },
            ]
        },
        aad="sync-push:u-admin-csd",
    )
    assert client.post("/api/v1/sync/students/push", headers=headers, json=push_env).status_code == 200

    monkeypatch.setattr(CloudinaryStorageService, "load_image_bytes", lambda _path: b"should-not-be-fetched")

    with SessionLocal() as db:
        cleared = db.scalar(select(Student).where(Student.roll_number == "26567T3091"))
        revoked = db.scalar(select(Student).where(Student.roll_number == "26567T3092"))
        assert cleared is not None and revoked is not None
        all_cleared_profiles = db.scalars(
            select(EnrollmentProfile).where(EnrollmentProfile.student_id == cleared.id)
        ).all()
        assert [p.id for p in all_cleared_profiles] == seeded_profile_ids
        assert all(not p.is_active for p in all_cleared_profiles)
        cleared_sub = db.scalar(select(EnrollmentSubmission).where(EnrollmentSubmission.roll_number == "26567T3091"))
        assert cleared_sub is not None and cleared_sub.photo_storage_path.startswith("[CONFIRMED_PURGED_")
        # Withdraw consent on second student and add an unapproved submission + stale profile
        db.add(
            BiometricConsentRevision(
                student_id=revoked.id,
                revision=1,
                granted=False,
                notice_version="DPDP_ACT_2023_V1",
                purpose="CLASSROOM_ATTENDANCE_RECOGNITION",
                recorded_by="u-admin-csd",
                source="portal",
            )
        )
        db.add(
            EnrollmentSubmission(
                id="sub-revoked-unapproved",
                roll_number="26567T3092",
                full_name="Revoked Consent Student",
                institutional_email="revoked@student.local",
                department="CSD",
                academic_year="2026-2030",
                cohort_id=revoked.cohort_id,
                photo_storage_path="https://res.cloudinary.com/demo/image/upload/v1/test.jpg",
                photo_sha256="abc123",
                photo_mime="image/jpeg",
                status=EnrollmentSubmissionStatus.PENDING_REVIEW,
                consent_acknowledged=False,
                consent_revision=1,
            )
        )
        db.commit()

    bundle, _ = _pull_decrypted_bundle(client, headers)
    by_roll = {u["roll_number"]: u for u in bundle["upserts"]}
    assert by_roll["26567T3092"]["embeddings"] == {}
    assert by_roll["26567T3092"]["portrait_base64"] is None
    assert by_roll["26567T3092"]["portrait_deleted"] is True


def test_same_push_reuses_submission_and_rename_respects_tombstone(sync_client, monkeypatch):
    from app.domain.models.student import EnrollmentSubmission
    from app.services.storage_service import CloudinaryStorageService

    client, SessionLocal = sync_client
    admin_tok = client.post("/api/v1/auth/login", json={"email": "admin.csd@college.edu", "password": "AdminPassSecret123!"}).json()["data"]["access_token"]
    headers = {"Authorization": f"Bearer {admin_tok}"}
    key_desc = client.get("/api/v1/sync/key", headers=headers).json()["data"]

    uploaded: list[str] = []
    deleted: list[str] = []
    monkeypatch.setattr(
        CloudinaryStorageService,
        "upload_enrollment_portrait",
        lambda file_bytes, roll_number: (uploaded.append(f"https://res.cloudinary.com/demo/{roll_number}_{len(uploaded)}.jpg") or uploaded[-1]),
    )
    monkeypatch.setattr(CloudinaryStorageService, "delete_image", lambda url: (deleted.append(url) or True))

    with SessionLocal() as db:
        from app.domain.models.academic import Cohort

        cohort = db.scalar(select(Cohort))
        assert cohort is not None
        s_dup = Student(id="stu-dup-sub", roll_number="26567T3093", full_name="Same Push Student", cohort_id=cohort.id)
        s_ren = Student(id="stu-ren-tomb", roll_number="26567T3094", full_name="Old Roll Student", cohort_id=cohort.id)
        db.add_all([s_dup, s_ren])
        db.flush()
        db.add(
            EnrollmentSubmission(
                id="sub-ren-tomb",
                roll_number="26567T3094",
                full_name="Old Roll Student",
                institutional_email="26567t3094@student.local",
                department="CSD",
                academic_year="2026-2030",
                cohort_id=cohort.id,
                photo_storage_path="[DELETED]",
                photo_sha256="dead",
                photo_mime="image/jpeg",
                consent_acknowledged=True,
                consent_revision=1,
            )
        )
        db.commit()

    push_env = _seal_client_envelope(
        key_id=key_desc["key_id"],
        server_point_b64=key_desc["public_key_point_b64"],
        payload={
            "operations": [
                {
                    "op_id": "op-dup-1",
                    "action": "UPSERT",
                    "roll_number": "26567T3093",
                    "full_name": "Same Push One",
                    "department": "CSD",
                    "portrait_base64": _make_jpeg_b64(480, 640, (20, 40, 60)),
                    "explicit_photo_upload": True,
                },
                {
                    "op_id": "op-dup-2",
                    "action": "UPSERT",
                    "roll_number": "26567T3093",
                    "full_name": "Same Push Two",
                    "department": "CSD",
                    "portrait_base64": _make_jpeg_b64(640, 800, (90, 120, 150)),
                    "explicit_photo_upload": True,
                },
                {
                    "op_id": "op-rename-with-stale-cache",
                    "action": "UPSERT",
                    "student_id": "stu-ren-tomb",
                    "roll_number": "26567T3095",
                    "full_name": "Renamed Roll Student",
                    "department": "CSD",
                    "portrait_base64": _make_jpeg_b64(480, 640, (10, 20, 30)),
                    "explicit_photo_upload": False,
                },
            ]
        },
        aad="sync-push:u-admin-csd",
    )
    assert client.post("/api/v1/sync/students/push", headers=headers, json=push_env).status_code == 200

    with SessionLocal() as db:
        subs_dup = db.scalars(select(EnrollmentSubmission).where(EnrollmentSubmission.roll_number == "26567T3093")).all()
        assert len(subs_dup) == 1
        assert subs_dup[0].photo_storage_path == uploaded[1]
        assert uploaded[0] in deleted
        subs_ren = db.scalars(select(EnrollmentSubmission).where(EnrollmentSubmission.roll_number == "26567T3095")).all()
        assert len(subs_ren) == 1
        assert subs_ren[0].photo_storage_path == "[DELETED]"

    # Verify metadata_only=True pull omits portrait bytes & embeddings while returning roll numbers.
    monkeypatch.setattr(CloudinaryStorageService, "load_image_bytes", lambda _p: (_ for _ in ()).throw(AssertionError("should not fetch")))
    meta_bundle, _ = _pull_decrypted_bundle(client, headers, metadata_only=True)
    meta_by_roll = {u["roll_number"]: u for u in meta_bundle["upserts"]}
    assert "26567T3093" in meta_by_roll
    assert meta_by_roll["26567T3093"]["portrait_base64"] is None
    assert meta_by_roll["26567T3093"]["embeddings"] == {}


def test_sync_security_audit_controls_sec01_through_sec11(sync_client, monkeypatch):
    from app.core.sync_crypto import SyncCryptoAuthority
    from app.domain.models.student import BiometricConsentRevision, BiometricDeletionRecord, EnrollmentSubmission
    from app.services.consent_service import record_consent
    from app.services.storage_service import CloudinaryStorageService

    client, SessionLocal = sync_client
    fac_tok = client.post("/api/v1/auth/login", json={"email": "fac.csd@college.edu", "password": "SyncPassSecret123!"}).json()["data"]["access_token"]
    fac_headers = {"Authorization": f"Bearer {fac_tok}"}
    admin_tok = client.post("/api/v1/auth/login", json={"email": "admin.csd@college.edu", "password": "AdminPassSecret123!"}).json()["data"]["access_token"]
    admin_headers = {"Authorization": f"Bearer {admin_tok}"}
    key_desc = client.get("/api/v1/sync/key", headers=admin_headers).json()["data"]

    # SEC-01: Faculty denied destructive DELETE and raw embedding injection; Developer denied in production & biometric pull
    for forbidden_op in (
        {"op_id": "fac-del", "action": "DELETE", "roll_number": "SEC01"},
        {"op_id": "fac-emb", "action": "UPSERT", "roll_number": "SEC01", "full_name": "Sec One", "department": "CSD", "embeddings": {"sface_128d_v1": _unit_vec(128)}},
    ):
        env = _seal_client_envelope(
            key_id=key_desc["key_id"],
            server_point_b64=key_desc["public_key_point_b64"],
            payload={"operations": [forbidden_op]},
            aad="sync-push:u-fac-csd",
        )
        assert client.post("/api/v1/sync/students/push", headers=fac_headers, json=env).status_code == 403

    with SessionLocal() as db:
        db.add(User(id="u-dev-audit", email="dev.audit@college.edu", hashed_password=hash_password("DevPassSecret123!"), role=UserRole.DEVELOPER, is_active=True))
        db.commit()
    dev_tok = client.post("/api/v1/auth/login", json={"email": "dev.audit@college.edu", "password": "DevPassSecret123!"}).json()["data"]["access_token"]
    dev_headers = {"Authorization": f"Bearer {dev_tok}"}
    assert client.post("/api/v1/sync/students/pull", headers=dev_headers, json={"client_point_b64": "A" * 88, "metadata_only": False}).status_code == 403
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    assert client.get("/api/v1/sync/key", headers=dev_headers).status_code == 403
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")

    # SEC-02 & SEC-03: Missing/outdated consent never exports templates; device vectors stay quarantined (provenance_verified=False); invalid vectors fail
    with SessionLocal() as db:
        coh = db.scalar(select(Cohort).where(Cohort.id == "cohort-csd-26"))
        s_none = Student(id="stu-no-cons", roll_number="SEC02A", full_name="No Consent", cohort_id=coh.id)
        s_old = Student(id="stu-old-cons", roll_number="SEC02B", full_name="Old Notice", cohort_id=coh.id)
        s_ok = Student(id="stu-ok-cons", roll_number="SEC02C", full_name="Valid Consent", cohort_id=coh.id)
        db.add_all([s_none, s_old, s_ok])
        db.flush()
        db.add(BiometricConsentRevision(student_id=s_old.id, revision=1, granted=True, notice_version="OLD_V0", purpose="CLASSROOM_ATTENDANCE_RECOGNITION", recorded_by="u-admin-csd", source="portal"))
        record_consent(db, s_ok.id, granted=True, actor_id="u-admin-csd", source="portal")
        for sid in (s_none.id, s_old.id):
            db.add(EnrollmentProfile(student_id=sid, model_artifact_id="hash", embedding_namespace="sface_128d_v1", embedding_dimension=128, provenance_verified=True, vector_data=_unit_vec(128), is_active=True))
        db.add(
            EnrollmentSubmission(
                id="sub-sec04",
                roll_number="SEC02C",
                full_name="Valid Consent",
                institutional_email="sec02c@student.local",
                department="CSD",
                academic_year="2026-2030",
                cohort_id=coh.id,
                photo_storage_path="https://res.cloudinary.com/demo/sec02c.jpg",
                photo_sha256="sha",
                photo_mime="image/jpeg",
                consent_acknowledged=True,
                consent_revision=1,
            )
        )
        db.commit()

    # Invalid embedding dimension rejected
    bad_dim_env = _seal_client_envelope(
        key_id=key_desc["key_id"],
        server_point_b64=key_desc["public_key_point_b64"],
        payload={"operations": [{"op_id": "bad-dim", "action": "UPSERT", "roll_number": "SEC02C", "full_name": "Valid Consent", "department": "CSD", "embeddings": {"sface_128d_v1": [0.1] * 3}}]},
        aad="sync-push:u-admin-csd",
    )
    assert client.post("/api/v1/sync/students/push", headers=admin_headers, json=bad_dim_env).status_code == 422

    # Valid client vector pushed by enrollment officer is quarantined (provenance_verified=False, is_active=False)
    dev_vec_env = _seal_client_envelope(
        key_id=key_desc["key_id"],
        server_point_b64=key_desc["public_key_point_b64"],
        payload={"operations": [{"op_id": "quar-vec", "action": "UPSERT", "roll_number": "SEC02C", "full_name": "Valid Consent", "department": "CSD", "embeddings": {"sface_128d_v1": _unit_vec(128)}}]},
        aad="sync-push:u-admin-csd",
    )
    assert client.post("/api/v1/sync/students/push", headers=admin_headers, json=dev_vec_env).status_code == 200
    with SessionLocal() as db:
        quar = db.scalar(select(EnrollmentProfile).where(EnrollmentProfile.student_id == "stu-ok-cons"))
        assert quar is not None and quar.provenance_verified is False and quar.is_active is False

    # SEC-02 & SEC-11: Missing & outdated consent blocked from pull; pull pagination respects limit=2 & has_more
    eph_priv = ec.generate_private_key(ec.SECP256R1())
    eph_pub = base64.b64encode(eph_priv.public_key().public_bytes(encoding=serialization.Encoding.X962, format=serialization.PublicFormat.UncompressedPoint)).decode("ascii")
    res_page = client.post("/api/v1/sync/students/pull", headers=admin_headers, json={"client_point_b64": eph_pub, "limit": 2})
    assert res_page.status_code == 200
    page1 = _open_server_envelope(client_priv=eph_priv, env=res_page.json()["data"])
    assert len(page1["upserts"]) == 2
    assert page1["has_more"] is True
    full_bundle, _ = _pull_decrypted_bundle(client, admin_headers)
    by_r = {u["roll_number"]: u for u in full_bundle["upserts"]}
    assert by_r["SEC02A"]["embeddings"] == {}
    assert by_r["SEC02B"]["embeddings"] == {}

    # SEC-04: Failed remote deletion stays PENDING_PURGE_ + FAILED record (never marked CONFIRMED_PURGED or [DELETED])
    monkeypatch.setattr(CloudinaryStorageService, "delete_image", lambda _u: (_ for _ in ()).throw(RuntimeError("cloudinary timeout")))
    fail_del_env = _seal_client_envelope(
        key_id=key_desc["key_id"],
        server_point_b64=key_desc["public_key_point_b64"],
        payload={"operations": [{"op_id": "sec04-del", "action": "DELETE", "roll_number": "SEC02C"}]},
        aad="sync-push:u-admin-csd",
    )
    assert client.post("/api/v1/sync/students/push", headers=admin_headers, json=fail_del_env).status_code == 200
    with SessionLocal() as db:
        sub = db.get(EnrollmentSubmission, "sub-sec04")
        rec = db.scalar(select(BiometricDeletionRecord).where(BiometricDeletionRecord.target_id == "sub-sec04"))
        assert sub is not None and sub.photo_storage_path.startswith("[PENDING_PURGE_")
        assert rec is not None and rec.status == "FAILED"

    # SEC-10: Production fails closed if SYNC_E2EE_PRIVATE_KEY_PEM is empty
    monkeypatch.setattr(SyncCryptoAuthority, "_private_key", None)
    monkeypatch.setattr(SyncCryptoAuthority, "_key_id", None)
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    with pytest.raises(ValueError, match="SYNC_E2EE_PRIVATE_KEY_PEM"):
        SyncCryptoAuthority._ensure_server_keypair()
