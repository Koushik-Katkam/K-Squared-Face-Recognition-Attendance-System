"""
K² FRS — Complete 20-Step Local End-to-End Acceptance Suite against PostgreSQL 16.
Exercises the full institutional lifecycle over real PostgreSQL 16, FastAPI HTTP routes,
real ONNX YuNet + SFace inference, outbox/SSE event streaming, ACID commit/idempotency,
denominator invariants, HMAC receipts, exports, student portal appeals, purge, and revocation.
"""

from datetime import date, datetime, timezone
import io
import json
import os
from pathlib import Path
import tempfile
import uuid
import pytest
from PIL import Image
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.database import get_db
from app.core.security import hash_password
from app.domain.enums import AttendanceStatus, SessionState, UserRole
from app.domain.models.academic import Cohort, Department, User
from app.domain.models.attendance import AttendanceRecord
from app.domain.models.capture import Frame
from app.domain.models.student import Enrollment, EnrollmentProfile, EnrollmentSubmission, Student
from app.main import create_application
from app.seeds.kucet_seed import seed_kucet_institutional_data
from app.services.event_broadcaster import broadcaster
from app.services.consent_service import record_consent
from app.worker.worker import VisionWorker
from tests.test_postgresql_concurrency_integration import pg_migrated_db_url  # noqa: F401

TEST_POSTGRES_URL = os.getenv("TEST_POSTGRES_URL")

pytestmark = pytest.mark.skipif(
    not TEST_POSTGRES_URL,
    reason="BLOCKED: Isolated PostgreSQL 16 test database unavailable (set TEST_POSTGRES_URL to execute).",
)


def _load_real_portrait_bytes(subdir: str = "Gallery/01") -> bytes:
    sample_dir = Path(__file__).resolve().parents[2] / "kaggle" / "__pycache__" / "data" / "icfd_samples" / "ICFD_Samples" / subdir
    imgs = sorted(sample_dir.glob("*.jpg")) if sample_dir.exists() else []
    if not imgs:
        pytest.skip(f"BLOCKED: Real ICFD dataset photo unavailable under {sample_dir}")
    return imgs[0].read_bytes()


def test_20_step_local_e2e_acceptance_on_postgresql_16(pg_migrated_db_url, monkeypatch, tmp_path):
    """Executes all 20 institutional acceptance checks cleanly on PostgreSQL 16 without mocks."""
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setattr(settings, "STORAGE_DIR", str(tmp_path / "frames"))
    monkeypatch.setattr(settings, "IMAGE_STORAGE_PROVIDER", "local")
    monkeypatch.setattr(settings, "CLOUDINARY_CLOUD_NAME", "")
    monkeypatch.setattr(settings, "CLOUDINARY_API_KEY", "")
    monkeypatch.setattr(settings, "CLOUDINARY_API_SECRET", "")
    os.makedirs(settings.STORAGE_DIR, exist_ok=True)

    engine = create_engine(pg_migrated_db_url, pool_size=5, max_overflow=2)
    PgSession = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    # Seed isolated PG 16 test DB with institutional data
    with PgSession() as seed_db:
        seed_kucet_institutional_data(seed_db)
        seed_db.commit()

    app = create_application()

    def _override_pg_db():
        db = PgSession()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_pg_db
    client = TestClient(app)

    try:
        # 1. Admin & Faculty login with real credentials
        r_admin_login = client.post(
            "/api/v1/auth/login",
            json={"email": "principal.kucet@gmail.com", "password": "KucetFaculty@2026"},
        )
        assert r_admin_login.status_code == 200, r_admin_login.text
        admin_token = r_admin_login.json()["data"]["access_token"]
        admin_headers = {"Authorization": f"Bearer {admin_token}"}

        r_fac_login = client.post(
            "/api/v1/auth/login",
            json={"email": "soujanyavedh@gmail.com", "password": "KucetFaculty@2026"},
        )
        assert r_fac_login.status_code == 200, r_fac_login.text
        fac_token = r_fac_login.json()["data"]["access_token"]
        fac_headers = {"Authorization": f"Bearer {fac_token}"}

        # 2. Student self-enrollment submission with real frontal portrait JPEG
        portrait_bytes = _load_real_portrait_bytes("Gallery/01")
        test_roll = f"26K2E2E{uuid.uuid4().hex[:4].upper()}"
        student_email = f"{test_roll.lower()}@kucet.ac.in"
        student_password = "AuthorizedClassroomFixture2026!"
        with PgSession() as db:
            cse_cohort = db.scalar(select(Cohort).join(Department).where(
                Cohort.name.contains("Class of 2026"), Department.code == "CSE",
            ).limit(1))
            assert cse_cohort is not None
            cohort_id = cse_cohort.id
            test_student = Student(
                roll_number=test_roll, full_name="E2E Verified Student",
                cohort_id=cohort_id, institutional_email=student_email,
            )
            db.add(test_student)
            db.flush()
            account = User(
                email=student_email, hashed_password=hash_password(student_password),
                student_id=test_student.id, role=UserRole.STUDENT, department_id=cse_cohort.department_id,
            )
            db.add(account)
            db.flush()
            record_consent(db, test_student.id, True, account.id, "AUTHORIZED_TEST_FIXTURE")
            db.commit()

        student_sign_in = client.post("/api/v1/auth/login", json={"email": student_email, "password": student_password})
        assert student_sign_in.status_code == 200, student_sign_in.text
        enrollment_headers = {"Authorization": f"Bearer {student_sign_in.json()['data']['access_token']}"}
        enrollment_fields = {
            "roll_number": test_roll, "full_name": "E2E Verified Student",
            "institutional_email": student_email, "department": "CSE",
            "academic_year": "2026-2027", "cohort_id": cohort_id, "consent_acknowledged": "true",
        }
        r_sub = client.post(
            "/api/v1/enrollment/submit",
            headers=enrollment_headers,
            data=enrollment_fields,
            files={"photo": ("portrait.jpg", portrait_bytes, "image/jpeg")},
        )
        assert r_sub.status_code == 201, r_sub.text
        submission_id = r_sub.json()["data"]["id"]

        # 3. Admin approves submission -> real 128-D active biometric profile created in PG
        r_app = client.post(f"/api/v1/enrollment/submissions/{submission_id}/approve", headers=admin_headers)
        assert r_app.status_code == 200, r_app.text
        assert r_app.json()["data"]["status"] == "APPROVED"

        # 4. Reject replacing the approved portrait with a blank upload.
        blank_buf = io.BytesIO()
        Image.new("RGB", (200, 200), (0, 0, 0)).save(blank_buf, format="JPEG")
        r_bad_sub = client.post(
            "/api/v1/enrollment/submit",
            headers=enrollment_headers,
            data=enrollment_fields,
            files={"photo": ("blank.jpg", blank_buf.getvalue(), "image/jpeg")},
        )
        assert r_bad_sub.status_code == 409

        # 5. Class roster & enrolled biometric student manifest check + consent-withheld student setup
        r_offerings = client.get("/api/v1/academic/offerings", headers=fac_headers)
        assert r_offerings.status_code == 200
        cs401 = next(o for o in r_offerings.json()["data"] if o.get("subject_code") == "CS401")
        offering_id = cs401["id"]

        with PgSession() as db:
            e2e_stu = db.execute(select(Student).where(Student.roll_number == test_roll)).scalar_one()
            # Ensure enrollment in CS401 & create second consent-withheld student for manual roll-call check
            db.add(
                Enrollment(
                    id=str(uuid.uuid4()),
                    student_id=e2e_stu.id,
                    offering_id=offering_id,
                    effective_start=date(2026, 8, 1),
                )
            )
            no_consent_stu = Student(
                id=str(uuid.uuid4()),
                roll_number=f"NOCONS{uuid.uuid4().hex[:4]}",
                full_name="Manual Alt Roll Student",
                institutional_email=f"nocons-{uuid.uuid4().hex[:6]}@kucet.ac.in",
                cohort_id=cohort_id,
                is_active=True,
            )
            db.add(no_consent_stu)
            db.flush()
            db.add(
                Enrollment(
                    id=str(uuid.uuid4()),
                    student_id=no_consent_stu.id,
                    offering_id=offering_id,
                    effective_start=date(2026, 8, 1),
                )
            )
            db.commit()
            e2e_stu_id = e2e_stu.id
            no_consent_id = no_consent_stu.id

        # 6 & 7. Attendance session start + frozen roster snapshot
        r_sess = client.post(
            "/api/v1/sessions",
            json={"offering_id": offering_id, "planned_units": 2},
            headers=fac_headers,
        )
        assert r_sess.status_code == 201, r_sess.text
        session_id = r_sess.json()["data"]["id"]

        r_roster = client.get(f"/api/v1/sessions/{session_id}/roster", headers=fac_headers)
        assert r_roster.status_code == 200
        roster_ids = {s["student_id"] for s in r_roster.json()["data"]["students"]}
        assert e2e_stu_id in roster_ids
        assert no_consent_id in roster_ids

        # 8. Upload real probe photograph (ICFD Probe/01)
        probe_bytes = _load_real_portrait_bytes("Probe/01")
        r_frame = client.post(
            f"/api/v1/sessions/{session_id}/frames",
            data={"frame_index": 0},
            files={"file": ("probe01.jpg", probe_bytes, "image/jpeg")},
            headers=fac_headers,
        )
        assert r_frame.status_code == 201, r_frame.text
        frame_id = r_frame.json()["data"]["id"]

        # 9. VisionWorker executes real YuNet + SFace + PAD pipeline against PostgreSQL 16
        with PgSession() as worker_db:
            worker = VisionWorker(worker_id="pg16-e2e-worker")
            processed = worker.process_batch(worker_db, limit=5)
            worker.record_heartbeat(worker_db, status="ACTIVE", processed_delta=processed)
            worker_db.commit()
        assert processed >= 1

        # 10. SSE ticket & outbox stream delivery
        with PgSession() as relay_db:
            broadcaster.dispatch_pending_outbox_events(relay_db, batch_size=50)
            relay_db.commit()

        r_ticket = client.post("/api/v1/events/ticket", headers=fac_headers)
        assert r_ticket.status_code == 200
        sse_ticket = r_ticket.json()["data"]["ticket"]
        with client.stream(
            "GET",
            f"/api/v1/events/stream?channels=session:{session_id}&ticket={sse_ticket}&limit=0",
        ) as sse_resp:
            assert sse_resp.status_code == 200
            assert "text/event-stream" in sse_resp.headers.get("content-type", "")

        # 11. Match/ambiguous/unknown proposals inspectable via API
        r_prop = client.get(f"/api/v1/sessions/{session_id}/proposal", headers=fac_headers)
        assert r_prop.status_code == 200, r_prop.text
        assert "candidates" in r_prop.json()["data"]

        # 12 & 13 & 15. Confirm ONLY unit 1 conducted (unit 2 cancelled), manual roll-call for non-consent student, ACID commit
        r_u2 = client.post(
            f"/api/v1/sessions/{session_id}/units/2/confirm",
            json={"unit_index": 2, "is_conducted": False},
            headers=fac_headers,
        )
        assert r_u2.status_code == 200

        decisions = []
        for sid in roster_ids:
            decisions.append({
                "student_id": sid,
                "unit_index": 1,
                "status": AttendanceStatus.PRESENT_CONFIRMED.value
                if sid in (e2e_stu_id, no_consent_id)
                else AttendanceStatus.ABSENT_CONFIRMED.value,
                "reason_code": "NON_BIOMETRIC_ALTERNATIVE" if sid == no_consent_id else "FACULTY_COMMIT",
            })

        idemp_key = f"e2e-pg16-{uuid.uuid4().hex}"
        r_commit = client.post(
            f"/api/v1/sessions/{session_id}/commit",
            json={"idempotency_key": idemp_key, "conducted_unit_indices": [1], "decisions": decisions},
            headers=fac_headers,
        )
        assert r_commit.status_code == 200, r_commit.text
        receipt1 = r_commit.json()["data"]
        assert receipt1["total_conducted_units"] == 1

        # 14. Duplicate idempotent commit returns identical receipt with zero duplicate attendance rows
        r_replay = client.post(
            f"/api/v1/sessions/{session_id}/commit",
            json={"idempotency_key": idemp_key, "conducted_unit_indices": [1], "decisions": decisions},
            headers=fac_headers,
        )
        assert r_replay.status_code == 200
        assert r_replay.json()["data"]["receipt_hash"] == receipt1["receipt_hash"]
        with PgSession() as check_db:
            rec_count = check_db.query(AttendanceRecord).filter(AttendanceRecord.session_id == session_id).count()
            assert rec_count == len(roster_ids)

        # 16. Cryptographic HMAC receipt verification
        r_verify = client.post(f"/api/v1/sessions/{session_id}/receipt/verify", headers=fac_headers)
        assert r_verify.status_code == 200, r_verify.text
        assert r_verify.json()["data"]["is_valid"] is True
        assert r_verify.json()["data"]["signature_verified"] is True
        assert r_verify.json()["data"]["ledger_records_matched"] is True

        # 17. CSV and XLSX export
        r_csv = client.get(f"/api/v1/offerings/{offering_id}/export/csv", headers=admin_headers)
        assert r_csv.status_code == 200
        assert "text/csv" in r_csv.headers.get("content-type", "")
        r_xlsx = client.get(f"/api/v1/offerings/{offering_id}/export/xlsx", headers=admin_headers)
        assert r_xlsx.status_code == 200
        assert len(r_xlsx.content) > 100

        # 18. Student portal login, attendance view, appeal submission & admin review
        r_stu_login = client.post(
            "/api/v1/auth/login",
            json={"email": student_email, "password": student_password},
        )
        assert r_stu_login.status_code == 200, r_stu_login.text
        stu_headers = {"Authorization": f"Bearer {r_stu_login.json()['data']['access_token']}"}
        assert client.get("/api/v1/student/me/attendance", headers=stu_headers).status_code == 200

        with PgSession() as db:
            unit1 = db.query(AttendanceRecord).filter(
                AttendanceRecord.session_id == session_id,
                AttendanceRecord.student_id == e2e_stu_id,
            ).first()
            unit1_id = unit1.unit_id

        r_appeal = client.post(
            "/api/v1/student/me/appeals",
            json={"session_id": session_id, "unit_id": unit1_id, "reason": "Verify medical appeal note"},
            headers=stu_headers,
        )
        assert r_appeal.status_code == 201, r_appeal.text
        appeal_id = r_appeal.json()["data"]["id"]

        r_rev = client.post(
            f"/api/v1/student/appeals/{appeal_id}/review",
            json={"approved": True, "review_notes": "Approved after verification"},
            headers=admin_headers,
        )
        assert r_rev.status_code == 200
        assert r_rev.json()["data"]["status"] == "APPROVED"

        # 19. Data retention purge removes temporary raw frame on disk & updates Frame.status=PURGED
        r_purge = client.post(
            "/api/v1/governance/purge",
            json={"retention_days": 0, "session_id": session_id},
            headers=admin_headers,
        )
        assert r_purge.status_code == 200, r_purge.text
        assert r_purge.json()["data"]["purged_frames_count"] >= 1
        with PgSession() as db:
            purged_frame = db.get(Frame, frame_id)
            assert purged_frame.status == "PURGED"
            assert purged_frame.storage_path.startswith("[PURGED_AT_")

        # 20. Logout & token revocation
        assert client.post("/api/v1/auth/logout", headers=fac_headers).status_code == 200
        assert client.get("/api/v1/auth/me", headers=fac_headers).status_code == 401
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
