"""
K² FRS — PostgreSQL 16 Concurrency, SKIP LOCKED, Outbox, RLS & Pool Integration Suite.
Requires an isolated disposable PostgreSQL test URL in TEST_POSTGRES_URL.
NEVER substitutes SQLite; skips explicitly when a PostgreSQL test server is unavailable.
"""

from datetime import date, datetime, timedelta, timezone
import os
from pathlib import Path
import threading
import uuid
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.core.database import build_engine
from app.domain.enums import AttendanceStatus, JobState, JobType, SessionState, UnitStatus, UserRole
from app.domain.models.academic import (
    AcademicYear,
    Cohort,
    Department,
    Faculty,
    Subject,
    SubjectOffering,
    Term,
    User,
)
from app.domain.models.attendance import AttendanceRecord
from app.domain.models.capture import CaptureBatch, Frame
from app.domain.models.job import VisionJob, WorkerHeartbeat
from app.domain.models.outbox import OutboxEvent
from app.domain.models.session import AttendanceSession, AttendanceUnit
from app.domain.models.student import Enrollment, Student
from app.schemas.events import EventMessage, RealtimeEventType
from app.seeds.kucet_seed import seed_kucet_institutional_data
from app.services.academic_service import AcademicService
from app.services.event_broadcaster import EventBroadcaster
from app.services.queue_service import QueueService

TEST_POSTGRES_URL = os.getenv("TEST_POSTGRES_URL")

pytestmark = pytest.mark.skipif(
    not TEST_POSTGRES_URL,
    reason="BLOCKED: Isolated PostgreSQL 16 test database unavailable (set TEST_POSTGRES_URL to execute).",
)


@pytest.fixture(scope="module")
def pg_migrated_db_url():
    """
    Creates an isolated temporary database on the configured PostgreSQL 16 server,
    runs full Alembic migrations to head, seeds institutional data, and drops it on teardown.
    """
    import psycopg2
    from psycopg2.extensions import ISOLATION_LEVEL_AUTOCOMMIT
    from urllib.parse import urlparse

    parsed = urlparse(TEST_POSTGRES_URL)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 5432
    user = parsed.username or "frs_local"
    password = parsed.password or ""
    admin_db = (parsed.path or "/postgres").lstrip("/") or "postgres"

    temp_db_name = f"frs_pg_int_{uuid.uuid4().hex[:8]}"
    admin_conn = psycopg2.connect(
        host=host, port=port, user=user, password=password, dbname=admin_db
    )
    admin_conn.set_isolation_level(ISOLATION_LEVEL_AUTOCOMMIT)
    cur = admin_conn.cursor()
    cur.execute(f"CREATE DATABASE {temp_db_name};")
    cur.close()
    admin_conn.close()

    isolated_url = f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{temp_db_name}"
    backend_root = Path(__file__).resolve().parent.parent
    cfg = Config(str(backend_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_root / "alembic"))
    cfg.set_main_option("sqlalchemy.url", isolated_url)
    command.upgrade(cfg, "head")

    try:
        yield isolated_url
    finally:
        try:
            admin_conn = psycopg2.connect(
                host=host, port=port, user=user, password=password, dbname=admin_db
            )
            admin_conn.set_isolation_level(ISOLATION_LEVEL_AUTOCOMMIT)
            cur = admin_conn.cursor()
            cur.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid != pg_backend_pid();",
                (temp_db_name,),
            )
            cur.execute(f"DROP DATABASE IF EXISTS {temp_db_name} WITH (FORCE);")
            cur.close()
            admin_conn.close()
        except Exception:
            pass


def _create_minimal_session_and_frames(db, frame_count: int = 3):
    dept = Department(id=str(uuid.uuid4()), code=f"D{uuid.uuid4().hex[:4]}", name="Dept")
    ay = AcademicYear(
        id=str(uuid.uuid4()),
        year_code=f"2026-{uuid.uuid4().hex[:4]}",
        start_date=date(2026, 8, 1),
        end_date=date(2027, 5, 31),
        is_current=True,
    )
    db.add_all([dept, ay])
    db.flush()

    term = Term(
        id=str(uuid.uuid4()),
        academic_year_id=ay.id,
        term_type="ODD",
        start_date=date(2026, 8, 1),
        end_date=date(2026, 12, 15),
    )
    cohort = Cohort(
        id=str(uuid.uuid4()),
        department_id=dept.id,
        name=f"Cohort-{uuid.uuid4().hex[:4]}",
        admission_year=2026,
        graduation_year=2030,
    )
    subject = Subject(
        id=str(uuid.uuid4()),
        department_id=dept.id,
        code=f"CS{uuid.uuid4().hex[:4]}",
        name="Systems",
    )
    user = User(
        id=str(uuid.uuid4()),
        email=f"fac-{uuid.uuid4().hex[:6]}@kucet.ac.in",
        hashed_password="hash",
        role=UserRole.FACULTY,
        department_id=dept.id,
    )
    db.add_all([term, cohort, subject, user])
    db.flush()

    fac = Faculty(
        id=str(uuid.uuid4()),
        user_id=user.id,
        department_id=dept.id,
        employee_id=f"EMP-{uuid.uuid4().hex[:6]}",
        full_name="Faculty",
    )
    offering = SubjectOffering(
        id=str(uuid.uuid4()),
        subject_id=subject.id,
        term_id=term.id,
        primary_cohort_id=cohort.id,
        section="A",
    )
    db.add_all([fac, offering])
    db.flush()

    session = AttendanceSession(
        id=str(uuid.uuid4()),
        offering_id=offering.id,
        faculty_id=fac.id,
        state=SessionState.CAPTURING,
    )
    db.add(session)
    db.flush()

    unit = AttendanceUnit(
        id=str(uuid.uuid4()),
        session_id=session.id,
        unit_index=1,
        is_conducted=True,
        status=UnitStatus.PENDING,
    )
    batch = CaptureBatch(id=str(uuid.uuid4()), session_id=session.id)
    db.add_all([unit, batch])
    db.flush()

    jobs = []
    for idx in range(frame_count):
        frame = Frame(
            id=str(uuid.uuid4()),
            batch_id=batch.id,
            frame_index=idx,
            content_sha256="a" * 64,
            mime_type="image/jpeg",
            width=640,
            height=480,
            storage_path=f"/tmp/frame_{idx}.jpg",
        )
        db.add(frame)
        db.flush()
        job = VisionJob(
            id=str(uuid.uuid4()),
            job_type=JobType.FRAME_DETECTION,
            frame_id=frame.id,
            session_id=session.id,
            status=JobState.PENDING,
            idempotency_key=f"idem-{uuid.uuid4().hex}",
            correlation_id=f"corr-{idx}",
        )
        db.add(job)
        jobs.append(job)

    student = Student(
        id=str(uuid.uuid4()),
        roll_number=f"R{uuid.uuid4().hex[:6]}",
        full_name="Student One",
        cohort_id=cohort.id,
    )
    db.add(student)
    db.commit()
    return session, unit, user, student, jobs


def test_postgresql_version_and_alembic_schema_tables(pg_migrated_db_url):
    """Verifies real PostgreSQL 16 runtime and full SQLAlchemy Base.metadata vs Alembic schema parity."""
    from sqlalchemy import inspect
    from app.core.database import Base
    import app.domain.models  # noqa: F401

    engine = create_engine(pg_migrated_db_url)
    with engine.connect() as conn:
        ver = conn.execute(text("SELECT version()")).scalar()
        assert "PostgreSQL 16" in ver
        insp = inspect(conn)
        db_tables = set(insp.get_table_names())
        assert len(db_tables) >= 30
        for tname, table in Base.metadata.tables.items():
            assert tname in db_tables, f"Missing table in Alembic PG schema: {tname}"
            db_cols = {c["name"] for c in insp.get_columns(tname)}
            model_cols = {c.name for c in table.columns}
            missing = model_cols - db_cols
            assert not missing, f"Missing columns on {tname} in Alembic PG schema: {missing}"
    engine.dispose()


def test_postgresql_skip_locked_concurrent_job_claims_have_zero_overlap(pg_migrated_db_url):
    """
    Tests real PostgreSQL FOR UPDATE SKIP LOCKED concurrency:
    Worker A holds an open transaction locking the first 2 pending jobs;
    Worker B concurrently claims up to 5 jobs and MUST immediately receive only the remaining 2
    without blocking or claiming any of Worker A's locked jobs.
    """
    engine = create_engine(pg_migrated_db_url, pool_size=5, max_overflow=0)
    SessionMaker = sessionmaker(bind=engine)

    with SessionMaker() as seed_db:
        _, _, _, _, seeded_jobs = _create_minimal_session_and_frames(seed_db, frame_count=4)
        seeded_ids = {j.id for j in seeded_jobs}

    session_a = SessionMaker()
    session_b = SessionMaker()
    worker_a_ids = []
    worker_b_ids = []

    try:
        # Worker A claims 2 jobs and holds transaction uncommitted
        jobs_a = QueueService.claim_jobs(session_a, worker_id="worker-alpha", limit=2)
        worker_a_ids = [j.id for j in jobs_a if j.id in seeded_ids]
        assert len(worker_a_ids) == 2

        # Worker B concurrently executes SKIP LOCKED in a separate thread/connection
        def _run_worker_b():
            nonlocal worker_b_ids
            jobs_b = QueueService.claim_jobs(session_b, worker_id="worker-beta", limit=5)
            worker_b_ids = [j.id for j in jobs_b if j.id in seeded_ids]

        t = threading.Thread(target=_run_worker_b)
        t.start()
        t.join(timeout=5.0)
        assert not t.is_alive(), "Worker B deadlocked or blocked despite FOR UPDATE SKIP LOCKED!"

        assert len(worker_b_ids) == 2
        assert set(worker_a_ids).isdisjoint(set(worker_b_ids))
        assert set(worker_a_ids) | set(worker_b_ids) == seeded_ids

        # Renew heartbeat & mark jobs completed on Worker A and B
        assert QueueService.heartbeat(session_a, worker_a_ids[0], "worker-alpha", jobs_a[0].lease_token) is True
        QueueService.complete_job(session_a, worker_a_ids[0], "worker-alpha", success=True, lease_token=jobs_a[0].lease_token)
        QueueService.complete_job(session_a, worker_a_ids[1], "worker-alpha", success=True, lease_token=jobs_a[1].lease_token)
        session_a.commit()
        session_b.commit()
    finally:
        session_a.close()
        session_b.close()
        engine.dispose()


def test_postgresql_outbox_skip_locked_concurrent_delivery(pg_migrated_db_url):
    """Verifies transactional outbox relay uses SKIP LOCKED without double-publishing."""
    engine = create_engine(pg_migrated_db_url, pool_size=5, max_overflow=0)
    SessionMaker = sessionmaker(bind=engine)
    broadcaster = EventBroadcaster()

    with SessionMaker() as seed_db:
        for i in range(4):
            ev = EventMessage(
                event_id=str(uuid.uuid4()),
                event_type=RealtimeEventType.SESSION_STATE_CHANGED,
                channel="session:pg-concurrent",
                payload={"idx": i},
                timestamp=datetime.now(timezone.utc),
            )
            broadcaster._write_outbox(ev, seed_db)
        seed_db.commit()

    db_1 = SessionMaker()
    db_2 = SessionMaker()
    try:
        # Hold batch=2 open in db_1 before committing
        first_batch = broadcaster.dispatch_pending_outbox_events(db_1, batch_size=2)
        second_batch = broadcaster.dispatch_pending_outbox_events(db_2, batch_size=5)
        db_1.commit()
        db_2.commit()
        assert first_batch == 2
        assert second_batch >= 2

        remaining = db_1.query(OutboxEvent).filter(OutboxEvent.is_published == False).count()
        assert remaining == 0
    finally:
        db_1.close()
        db_2.close()
        engine.dispose()


def test_postgresql_sse_connection_pool_recovery_no_leak(pg_migrated_db_url):
    """
    Ensures repeated short-lived DB checkouts (as used by /events/stream SSE auth/replay)
    promptly return connections to the pool under tight pool_size=2, max_overflow=0 bounds.
    """
    engine = build_engine(pg_migrated_db_url, pool_size=2, max_overflow=0, pool_timeout=2)
    SessionMaker = sessionmaker(bind=engine)

    try:
        for _ in range(12):
            db = SessionMaker()
            try:
                assert db.execute(text("SELECT 1")).scalar() == 1
            finally:
                db.close()

        assert engine.pool.checkedout() == 0
    finally:
        engine.dispose()


def test_postgresql_worker_heartbeat_persistence(pg_migrated_db_url):
    """Verifies WorkerHeartbeat persistence and fresh vs stale timestamp queries."""
    engine = create_engine(pg_migrated_db_url)
    SessionMaker = sessionmaker(bind=engine)
    now = datetime.now(timezone.utc)

    with SessionMaker() as db:
        fresh_hb = WorkerHeartbeat(
            worker_id=f"worker-fresh-{uuid.uuid4().hex[:6]}",
            status="READY",
            last_heartbeat_at=now,
            models_verified=True,
            detector_hash="det123",
            recognizer_hash="rec123",
            processed_jobs_count=42,
        )
        stale_hb = WorkerHeartbeat(
            worker_id=f"worker-stale-{uuid.uuid4().hex[:6]}",
            status="READY",
            last_heartbeat_at=now - timedelta(minutes=5),
            models_verified=True,
            processed_jobs_count=10,
        )
        db.add_all([fresh_hb, stale_hb])
        db.commit()

        cutoff = now - timedelta(seconds=45)
        active = db.execute(
            select(WorkerHeartbeat).where(WorkerHeartbeat.last_heartbeat_at >= cutoff)
        ).scalars().all()
        active_ids = {h.worker_id for h in active}
        assert fresh_hb.worker_id in active_ids
        assert stale_hb.worker_id not in active_ids
    engine.dispose()


def test_postgresql_row_level_security_enabled_and_enforced(pg_migrated_db_url):
    """Verifies PostgreSQL RLS is enabled on sensitive tables and unprivileged roles are blocked."""
    engine = create_engine(pg_migrated_db_url)
    protected_tables = {
        "students",
        "attendance_records",
        "attendance_sessions",
        "enrollment_profiles",
        "outbox_events",
        "worker_heartbeats",
    }
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT tablename, rowsecurity FROM pg_tables WHERE schemaname = 'public'")
        ).fetchall()
        rls_map = {row[0]: bool(row[1]) for row in rows}
        for tbl in protected_tables:
            assert rls_map.get(tbl) is True, f"RLS not enabled on PostgreSQL table: {tbl}"

        # Verify an unprivileged role without bypassrls sees zero rows under RLS
        anon_role = f"frs_rls_probe_{uuid.uuid4().hex[:6]}"
        conn.execute(text(f"CREATE ROLE {anon_role} NOLOGIN NOSUPERUSER NOBYPASSRLS"))
        conn.execute(text(f"GRANT {anon_role} TO CURRENT_USER"))
        conn.execute(text(f"GRANT USAGE ON SCHEMA public TO {anon_role}"))
        conn.execute(text(f"GRANT SELECT ON public.students, public.users TO {anon_role}"))
        conn.execute(text(f"SET LOCAL ROLE {anon_role}"))
        visible = conn.execute(text("SELECT count(*) FROM public.students")).scalar()
        assert visible == 0
        conn.rollback()
    engine.dispose()


def test_postgresql_department_isolation_and_duplicate_attendance_constraint(pg_migrated_db_url):
    """Verifies department scoping under real PG queries and UniqueConstraint enforcement."""
    engine = create_engine(pg_migrated_db_url)
    SessionMaker = sessionmaker(bind=engine)

    with SessionMaker() as db:
        seed_kucet_institutional_data(db)
        db.commit()

        ece_dept = db.execute(select(Department).where(Department.code == "ECE")).scalar_one()
        cse_dept = db.execute(select(Department).where(Department.code == "CSE")).scalar_one()
        ece_admin = User(
            id=str(uuid.uuid4()),
            email=f"ece-admin-{uuid.uuid4().hex[:6]}@kucet.ac.in",
            hashed_password="hash",
            role=UserRole.ADMIN,
            department_id=ece_dept.id,
        )
        db.add(ece_admin)
        db.flush()

        scoped_students = AcademicService.get_students_scoped(db, ece_admin, limit=100)
        for stu in scoped_students:
            cohort = db.get(Cohort, stu.cohort_id)
            assert cohort.department_id == ece_dept.id
            assert cohort.department_id != cse_dept.id

        # Duplicate attendance record on same (session_id, unit_id, student_id) must fail closed in PostgreSQL
        session, unit, fac_user, student, _ = _create_minimal_session_and_frames(db, frame_count=1)
        rec1 = AttendanceRecord(
            id=str(uuid.uuid4()),
            session_id=session.id,
            unit_id=unit.id,
            student_id=student.id,
            status=AttendanceStatus.PRESENT_CONFIRMED,
            finalized_by_user_id=fac_user.id,
        )
        db.add(rec1)
        db.commit()

        rec2 = AttendanceRecord(
            id=str(uuid.uuid4()),
            session_id=session.id,
            unit_id=unit.id,
            student_id=student.id,
            status=AttendanceStatus.PRESENT_CONFIRMED,
            finalized_by_user_id=fac_user.id,
        )
        db.add(rec2)
        with pytest.raises(IntegrityError) as exc_info:
            db.commit()
        assert "uq_attendance_ledger_unit_student" in str(exc_info.value)
        db.rollback()
    engine.dispose()


def test_postgresql_reclaimed_job_rejects_prior_generation(pg_migrated_db_url):
    engine = create_engine(pg_migrated_db_url)
    sessions = sessionmaker(bind=engine)
    try:
        with sessions() as seed:
            _, _, _, _, jobs = _create_minimal_session_and_frames(seed, frame_count=1)
            job = jobs[0]
            job.created_at = datetime(2000, 1, 1, tzinfo=timezone.utc)
            job_id = job.id
            seed.commit()

        with sessions() as original, sessions() as replacement:
            [first] = QueueService.claim_jobs(original, "shared-worker-id", limit=1)
            assert first.id == job_id
            first_token = first.lease_token
            first.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            original.commit()

            [second] = QueueService.claim_jobs(replacement, "shared-worker-id", limit=1)
            assert second.id == job_id
            second_token = second.lease_token
            assert second_token and second_token != first_token
            replacement.commit()

            assert not QueueService.heartbeat(original, job_id, "shared-worker-id", first_token)
            with pytest.raises(ValueError, match="stale or fenced"):
                QueueService.complete_job(original, job_id, "shared-worker-id", True, lease_token=first_token)
            with pytest.raises(ValueError, match="stale or fenced"):
                QueueService.record_job_failure(
                    original, job_id, "delayed failure", worker_id="shared-worker-id", lease_token=first_token,
                )
            original.rollback()
            QueueService.complete_job(replacement, job_id, "shared-worker-id", True, lease_token=second_token)
            replacement.commit()
            assert original.get(VisionJob, job_id).status == JobState.SUCCEEDED
    finally:
        engine.dispose()


def test_student_withdrawal_and_worker_purge_under_runtime_roles(pg_migrated_db_url, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from sqlalchemy.engine import make_url
    from sqlalchemy.orm import Session
    from app.core.config import settings
    from app.core.database import get_db, set_rls_session_context
    from app.core.security import hash_password
    from app.domain.models.student import BiometricDeletionRecord, EnrollmentProfile, EnrollmentSubmission
    from app.domain.models.model_registry import ModelArtifact
    from app.main import create_application
    from app.services.governance_service import GovernanceService

    base_url = make_url(pg_migrated_db_url)
    owner = create_engine(base_url)
    app_engine = create_engine(base_url.set(username="k2_app", password=os.environ["APP_DB_PASSWORD"]))
    worker_engine = create_engine(base_url.set(username="k2_worker", password=os.environ["APP_DB_WORKER_PASSWORD"]))
    monkeypatch.setattr(settings, "STORAGE_DIR", str(tmp_path))
    asset = tmp_path / "synthetic-fixture.bin"
    asset.write_bytes(b"synthetic-test-locator")

    try:
        with Session(owner) as db:
            _, _, _, student, _ = _create_minimal_session_and_frames(db, frame_count=0)
            student_id = student.id
            actor = User(email=f"{student_id}@example.org", hashed_password=hash_password("RoleFixturePassword2026!"),
                         role=UserRole.STUDENT, student_id=student.id)
            model = ModelArtifact(name="fixture", task="RECOGNITION", source_uri="fixture",
                                  source_revision="test", sha256_hash=uuid.uuid4().hex * 2,
                                  code_license="fixture", weight_license="fixture", data_provenance="synthetic",
                                  input_width=1, input_height=1, embedding_dimension=1)
            db.add_all([actor, model])
            db.flush()
            profile = EnrollmentProfile(student_id=student.id, model_artifact_id=model.id,
                                        embedding_namespace="fixture", embedding_dimension=1, vector_data=[1.0])
            portrait = EnrollmentSubmission(roll_number=student.roll_number, full_name="Fixture",
                                            institutional_email=actor.email, department="Fixture",
                                            academic_year="2026", photo_storage_path=str(asset),
                                            photo_sha256="0" * 64, photo_mime="image/jpeg", consent_acknowledged=True)
            db.add_all([profile, portrait])
            db.commit()
            portrait_id, profile_id = portrait.id, profile.id
            email = actor.email

        def runtime_db():
            with Session(app_engine) as session:
                yield session
                session.commit()

        app = create_application()
        app.dependency_overrides[get_db] = runtime_db
        client = TestClient(app)
        initial = client.post("/api/v1/auth/login", json={"email": email, "password": "RoleFixturePassword2026!"})
        assert initial.status_code == 200, initial.text
        original_auth = {"Authorization": f"Bearer {initial.json()['data']['access_token']}"}
        refreshed = client.post("/api/v1/auth/refresh", headers=original_auth)
        assert refreshed.status_code == 200, refreshed.text
        assert client.post("/api/v1/auth/refresh", headers=original_auth).status_code == 401
        token = refreshed.json()["data"]["access_token"]
        response = client.post("/api/v1/governance/consent", json={
            "student_id": student_id, "consent_active": False, "reason": "Withdrawing for fixture test",
        }, headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 200, response.text
        assert response.json()["data"]["biometric_consent_active"] is False
        assert asset.exists()
        with Session(owner) as db:
            assert db.get(EnrollmentProfile, profile_id).vector_data == []
            job = db.scalars(select(BiometricDeletionRecord).where(
                BiometricDeletionRecord.target_id == portrait_id,
            )).one()
            assert job.status == "PENDING"
            job_id = job.id

        # Worker A is paused during storage I/O. Expire its committed claim,
        # let worker B complete recovery, then return A's obsolete failure.
        physical_delete = GovernanceService._perform_physical_storage_deletion
        claim_tokens = []
        def reclaim_and_delete(path):
            with Session(worker_engine) as second:
                set_rls_session_context(second, user_id="recovery-worker", role="WORKER")
                pending = second.get(BiometricDeletionRecord, job_id)
                claim_tokens.append(pending.claim_token)
                pending.updated_at = datetime.now(timezone.utc) - timedelta(minutes=6)
                second.commit()

                def delete_under_new_claim(locator):
                    second.refresh(pending)
                    claim_tokens.append(pending.claim_token)
                    return physical_delete(locator)

                with monkeypatch.context() as scoped:
                    scoped.setattr(GovernanceService, "_perform_physical_storage_deletion", delete_under_new_claim)
                    assert GovernanceService.process_pending_biometric_deletions(second, record_ids=[job_id])["confirmed"] == 1
            return False, 0, "Late result from original worker"

        monkeypatch.setattr(GovernanceService, "_perform_physical_storage_deletion", reclaim_and_delete)
        with Session(worker_engine) as db:
            set_rls_session_context(db, user_id="withdrawal-test-worker", role="WORKER")
            outcome = GovernanceService.process_pending_biometric_deletions(db, record_ids=[job_id])
            assert outcome["processed"] == 1 and outcome["failed"] == outcome["confirmed"] == 0
            assert db.scalar(text("SELECT current_user")) == "k2_worker"
        assert all(claim_tokens) and len(set(claim_tokens)) == 2
        assert not asset.exists()
        with Session(owner) as db:
            assert db.get(BiometricDeletionRecord, job_id).status == "CONFIRMED"
            assert db.get(EnrollmentSubmission, portrait_id).photo_storage_path.startswith("[CONFIRMED_PURGED_")
    finally:
        owner.dispose()
        app_engine.dispose()
        worker_engine.dispose()


def test_account_invitation_recovery_and_isolated_sessions_under_runtime_role(pg_migrated_db_url):
    from fastapi.testclient import TestClient
    from sqlalchemy.engine import make_url
    from sqlalchemy.orm import Session
    from app.core.database import get_db
    from app.core.security import hash_password
    from app.domain.models.account_grant import AccountGrant
    from app.main import create_application

    base = make_url(pg_migrated_db_url)
    owner = create_engine(base)
    runtime = create_engine(base.set(username="k2_app", password=os.environ["APP_DB_PASSWORD"]))

    def runtime_db():
        with Session(runtime) as db:
            yield db
            db.commit()

    def auth(client, email, password):
        response = client.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert response.status_code == 200, response.text
        return {"Authorization": f"Bearer {response.json()['data']['access_token']}"}

    try:
        admin_password = "AdminFixturePassword2026!"
        with Session(owner) as db:
            admin_dept = Department(code="INVITE", name="Account test department")
            db.add(admin_dept)
            db.flush()
            department_id = admin_dept.id
            db.add(User(email="account-admin@example.org", hashed_password=hash_password(admin_password),
                        role=UserRole.ADMIN, department_id=department_id))
            db.commit()
        app = create_application()
        app.dependency_overrides[get_db] = runtime_db
        client = TestClient(app)
        admin = auth(client, "account-admin@example.org", admin_password)
        faculty_email = "account-faculty@example.org"
        first_password = "FacultyFixturePassword2026!"
        next_password = "ReplacementFixturePassword2026!"
        invitation = client.post("/api/v1/auth/invitations", headers=admin, json={
            "email": faculty_email, "role": "FACULTY", "department_id": department_id,
            "current_password": admin_password, "full_name": "Fixture Faculty", "employee_id": "INVITE-01",
        })
        assert invitation.status_code == 201, invitation.text
        assert invitation.headers["cache-control"] == "no-store"
        invite = invitation.json()["data"]
        assert client.post("/api/v1/auth/login", json={
            "email": faculty_email, "password": first_password,
        }).status_code == 401
        redeem = "/api/v1/auth/account-code/redeem"
        activated = client.post(redeem, json={"code": invite["code"], "new_password": first_password})
        assert activated.status_code == 200, activated.text
        assert client.post(redeem, json={"code": invite["code"], "new_password": next_password}).status_code == 401

        first, second = auth(client, faculty_email, first_password), auth(client, faculty_email, first_password)
        inventory_path = f"/api/v1/auth/users/{invite['user_id']}/sessions"
        managed_sessions = client.get(inventory_path, headers=admin)
        assert managed_sessions.status_code == 200, managed_sessions.text
        assert len(managed_sessions.json()["data"]) == 2
        own = client.get("/api/v1/auth/sessions", headers=first)
        assert own.status_code == 200, own.text
        current_id = next(row["id"] for row in own.json()["data"] if row["current"])
        revoked = client.post(f"{inventory_path}/{current_id}/revoke", headers=admin, json={"reason": "Fixture lost device"})
        assert revoked.status_code == 200, revoked.text
        assert client.get("/api/v1/auth/me", headers=first).status_code == 401
        assert client.get("/api/v1/auth/me", headers=second).status_code == 200

        channel = f"user:{invite['user_id']}"
        ticket = client.post("/api/v1/events/ticket", headers=second, json={"channels": [channel]})
        assert ticket.status_code == 200, ticket.text
        params = {"channels": channel, "limit": 0, "ticket": ticket.json()["data"]["ticket"]}
        connected = client.get("/api/v1/events/stream", params=params)
        assert connected.status_code == 200, connected.text
        assert client.get("/api/v1/events/stream", params=params).status_code == 401

        recovery = client.post(f"/api/v1/auth/users/{invite['user_id']}/recovery-code", headers=admin, json={
            "current_password": admin_password,
        })
        assert recovery.status_code == 200, recovery.text
        recovery_code = recovery.json()["data"]["code"]
        renewed = client.post(redeem, json={"code": recovery_code, "new_password": next_password})
        assert renewed.status_code == 200, renewed.text
        assert client.get("/api/v1/auth/me", headers=second).status_code == 401
        assert auth(client, faculty_email, next_password)
        with Session(owner) as db:
            grants = db.scalars(select(AccountGrant).where(AccountGrant.user_id == invite["user_id"])).all()
            assert len(grants) == 2 and all(grant.consumed_at for grant in grants)
            assert {grant.digest for grant in grants}.isdisjoint({invite["code"], recovery_code})
    finally:
        runtime.dispose()
        owner.dispose()
