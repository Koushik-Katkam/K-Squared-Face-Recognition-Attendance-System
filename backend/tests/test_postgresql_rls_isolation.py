"""PostgreSQL 16 FORCE RLS, catalog coverage, and non-superuser isolation tests."""

from datetime import date
import os
import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.database import Base
import app.domain.models  # noqa: F401
from app.domain.enums import SessionState, UserRole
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
from app.domain.models.session import AttendanceSession


def _pg_url() -> str:
    url = os.environ.get("TEST_POSTGRES_URL", "").strip()
    if not url:
        pytest.skip("TEST_POSTGRES_URL not set; skipping PostgreSQL 16 RLS isolation suite.")
    return url


def test_all_orm_tables_have_force_rls_enabled():
    """Verify every ORM table in Base.metadata has both rowsecurity=true and relforcerowsecurity=true."""
    engine = create_engine(_pg_url())
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
                    FROM pg_class c
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = 'public' AND c.relkind = 'r'
                    """
                )
            ).fetchall()
    finally:
        engine.dispose()

    pg_rls = {r[0]: (bool(r[1]), bool(r[2])) for r in rows}
    missing_tables = [t for t in Base.metadata.tables if t not in pg_rls]
    assert not missing_tables, f"Tables missing from PostgreSQL schema: {missing_tables}"

    not_enabled = [t for t in Base.metadata.tables if not pg_rls[t][0]]
    not_forced = [t for t in Base.metadata.tables if not pg_rls[t][1]]
    assert not not_enabled, f"Tables without ENABLE ROW LEVEL SECURITY: {not_enabled}"
    assert not not_forced, f"Tables without FORCE ROW LEVEL SECURITY: {not_forced}"


def _seed_probe_offerings(db):
    if not db.get(Department, "rls-dept-cse"):
        db.add_all([
            Department(id="rls-dept-cse", name="RLS CSE", code="RLSCSE"),
            Department(id="rls-dept-ece", name="RLS ECE", code="RLSECE"),
            AcademicYear(id="rls-ay-1", year_code="2026-27-RLS", start_date=date(2026, 6, 1), end_date=date(2027, 5, 31)),
            Term(id="rls-term-1", academic_year_id="rls-ay-1", term_type="ODD", start_date=date(2026, 6, 1), end_date=date(2026, 11, 30)),
            Cohort(id="rls-coh-cse", department_id="rls-dept-cse", name="RLS-CSE-26", admission_year=2026, graduation_year=2030),
            Cohort(id="rls-coh-ece", department_id="rls-dept-ece", name="RLS-ECE-26", admission_year=2026, graduation_year=2030),
            Subject(id="rls-sub-cse", department_id="rls-dept-cse", code="RLS101", name="RLS Security", credits=3),
            Subject(id="rls-sub-ece", department_id="rls-dept-ece", code="RLS102", name="RLS Signals", credits=3),
            SubjectOffering(id="rls-off-cse", subject_id="rls-sub-cse", term_id="rls-term-1", primary_cohort_id="rls-coh-cse", section="A"),
            SubjectOffering(id="rls-off-ece", subject_id="rls-sub-ece", term_id="rls-term-1", primary_cohort_id="rls-coh-ece", section="A"),
            User(id="rls-user-1", email="rls.fac@kucet.ac.in", hashed_password="x", role=UserRole.FACULTY, department_id="rls-dept-cse"),
            Faculty(id="rls-fac-1", user_id="rls-user-1", employee_id="RLSFAC01", full_name="RLS Faculty", department_id="rls-dept-cse"),
        ])
        db.flush()


def test_non_superuser_nobyppassrls_department_isolation():
    """Verify a NOBYPASSRLS non-owner role cannot read/mutate cross-department attendance_sessions."""
    engine = create_engine(_pg_url())
    SessionLocal = sessionmaker(bind=engine)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    DO $$
                    BEGIN
                        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_rls_probe') THEN
                            CREATE ROLE k2_rls_probe NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
                        END IF;
                    END $$;
                    GRANT USAGE ON SCHEMA public TO k2_rls_probe;
                    GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO k2_rls_probe;
                    """
                )
            )

        with SessionLocal() as db:
            db.execute(text("SET LOCAL app.bypass_rls = 'on'"))
            _seed_probe_offerings(db)
            if not db.get(AttendanceSession, "rls-ses-cse"):
                db.add_all([
                    AttendanceSession(id="rls-ses-cse", offering_id="rls-off-cse", faculty_id="rls-fac-1", state=SessionState.CAPTURING, planned_units=1),
                    AttendanceSession(id="rls-ses-ece", offering_id="rls-off-ece", faculty_id="rls-fac-1", state=SessionState.CAPTURING, planned_units=1),
                ])
            db.commit()

        with engine.begin() as conn:
            conn.execute(text("SET LOCAL ROLE k2_rls_probe"))
            unset_count = conn.execute(
                text("SELECT count(*) FROM attendance_sessions WHERE id IN ('rls-ses-cse', 'rls-ses-ece')")
            ).scalar()
            assert unset_count == 0

            conn.execute(text("SET LOCAL app.current_department_id = 'rls-dept-cse'"))
            cse_ids = [
                r[0]
                for r in conn.execute(
                    text("SELECT id FROM attendance_sessions WHERE id IN ('rls-ses-cse', 'rls-ses-ece')")
                ).fetchall()
            ]
            assert cse_ids == ["rls-ses-cse"]

            updated_ece = conn.execute(
                text("UPDATE attendance_sessions SET planned_units = 2 WHERE id = 'rls-ses-ece'")
            ).rowcount
            assert updated_ece == 0

            deleted_ece = conn.execute(
                text("DELETE FROM attendance_sessions WHERE id = 'rls-ses-ece'")
            ).rowcount
            assert deleted_ece == 0

            # Verify cross-department INSERT is blocked by WITH CHECK policy
            import sqlalchemy.exc
            with pytest.raises(sqlalchemy.exc.ProgrammingError) as exc_info:
                with conn.begin_nested():
                    conn.execute(
                        text(
                            "INSERT INTO attendance_sessions (id, offering_id, faculty_id, state, planned_units) "
                            "VALUES ('rls-ses-cross-ins', 'rls-off-ece', 'rls-fac-1', 'CAPTURING', 1)"
                        )
                    )
            assert "row-level security policy" in str(exc_info.value).lower()

            # Verify cross-department transfer (changing offering_id to another department) is blocked
            with pytest.raises(sqlalchemy.exc.ProgrammingError) as exc_info:
                with conn.begin_nested():
                    conn.execute(
                        text(
                            "UPDATE attendance_sessions SET offering_id = 'rls-off-ece' WHERE id = 'rls-ses-cse'"
                        )
                    )
            assert "row-level security policy" in str(exc_info.value).lower()
    finally:
        with engine.begin() as conn:
            conn.execute(text("SET LOCAL app.bypass_rls = 'on'"))
            conn.execute(text("DELETE FROM attendance_sessions WHERE id IN ('rls-ses-cse', 'rls-ses-ece', 'rls-ses-cross-ins')"))
        engine.dispose()


def test_rls_context_persists_across_commit():
    """Verify SQLAlchemy after_begin listener re-applies RLS settings across session.commit() (NEW-17)."""
    from app.core.database import set_rls_session_context
    engine = create_engine(_pg_url())
    SessionLocal = sessionmaker(bind=engine)
    session = SessionLocal()
    try:
        set_rls_session_context(
            session,
            user_id="test-user-commit",
            role="FACULTY",
            department_id="dept-persists-test",
            bypass_rls=False,
        )

        val1 = session.execute(text("SELECT current_setting('app.current_department_id', true)")).scalar()
        assert val1 == "dept-persists-test"

        # Explicit commit ending initial transaction
        session.commit()

        # In a new transaction on the same session, listener re-applies RLS settings
        val2 = session.execute(text("SELECT current_setting('app.current_department_id', true)")).scalar()
        assert val2 == "dept-persists-test", "RLS context lost across session.commit()!"

        role_val = session.execute(text("SELECT current_setting('app.current_role', true)")).scalar()
        assert role_val == "FACULTY"
    finally:
        session.close()
        engine.dispose()


def test_k2_app_role_authentication_bootstrap():
    """Verify non-superuser k2_app role can SELECT from users for authentication bootstrapping (NEW-16)."""
    engine = create_engine(_pg_url())
    try:
        with engine.begin() as conn:
            # Ensure k2_app role exists in test environment
            conn.execute(
                text(
                    """
                    DO $$
                    BEGIN
                        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_app') THEN
                            CREATE ROLE k2_app NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
                        END IF;
                    END $$;
                    GRANT USAGE ON SCHEMA public TO k2_app;
                    GRANT SELECT ON public.users TO k2_app;
                    """
                )
            )

        with Session(engine) as db:
            for suffix in ("first", "second"):
                email = f"rls-scope-{suffix}@example.org"
                if not db.scalar(select(User.id).where(User.email == email)):
                    db.add(User(email=email, hashed_password="unused", role=UserRole.FACULTY))
            db.commit()

        with engine.begin() as conn:
            conn.execute(text("SET LOCAL ROLE k2_app"))
            assert conn.scalar(text("SELECT count(*) FROM public.users")) == 0
            conn.execute(text("SELECT set_config('app.login_email', :email, true)"),
                         {"email": "rls-scope-first@example.org"})
            assert conn.scalars(text("SELECT email FROM public.users")).all() == ["rls-scope-first@example.org"]
            from sqlalchemy.exc import ProgrammingError
            with pytest.raises(ProgrammingError), conn.begin_nested():
                conn.execute(text("UPDATE public.users SET role = 'SUPER_ADMIN'"))

        with engine.begin() as conn:
            conn.execute(text("SET LOCAL ROLE k2_app"))
            assert conn.scalar(text("SELECT count(*) FROM public.users")) == 0
    finally:
        engine.dispose()


def test_k2_worker_least_privilege_enforcement():
    """Verify k2_worker role can process jobs but is DENIED user deletion and student profile deletion (NEW-15)."""
    import sqlalchemy.exc
    engine = create_engine(_pg_url())
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    DO $$
                    BEGIN
                        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_worker') THEN
                            CREATE ROLE k2_worker NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
                        END IF;
                    END $$;
                    GRANT USAGE ON SCHEMA public TO k2_worker;
                    GRANT SELECT ON public.users, public.enrollment_profiles TO k2_worker;
                    GRANT SELECT, INSERT, UPDATE ON public.vision_jobs, public.worker_heartbeats TO k2_worker;
                    """
                )
            )

        with engine.connect() as conn:
            conn.execute(text("SET ROLE k2_worker"))

            # Allowed operations: querying heartbeat/jobs
            heartbeat_count = conn.execute(text("SELECT count(*) FROM public.worker_heartbeats")).scalar()
            assert isinstance(heartbeat_count, int)

            # Forbidden operations: DELETE from users (must raise ProgrammingError / InsufficientPrivilege)
            with pytest.raises(sqlalchemy.exc.ProgrammingError) as exc_info:
                with conn.begin_nested():
                    conn.execute(text("DELETE FROM public.users WHERE id = 'test-nonexistent'"))
            assert "permission denied" in str(exc_info.value).lower()

            # Forbidden operations: DELETE from enrollment_profiles
            with pytest.raises(sqlalchemy.exc.ProgrammingError) as exc_info:
                with conn.begin_nested():
                    conn.execute(text("DELETE FROM public.enrollment_profiles WHERE id = 'test-nonexistent'"))
            assert "permission denied" in str(exc_info.value).lower()

            conn.execute(text("RESET ROLE"))
    finally:
        engine.dispose()


def test_connection_reuse_and_identity_leakage_prevention():
    """Verify connection pooling / reuse resets RLS context parameters to prevent tenant bleed."""
    from app.core.database import set_rls_session_context
    engine = create_engine(_pg_url(), pool_size=1, max_overflow=0)
    SessionLocal = sessionmaker(bind=engine)

    # Session 1: Sets Faculty A (dept A)
    session1 = SessionLocal()
    set_rls_session_context(
        session1,
        user_id="faculty-user-a",
        role="FACULTY",
        department_id="dept-secret-alpha",
        bypass_rls=False,
    )
    val1 = session1.execute(text("SELECT current_setting('app.current_department_id', true)")).scalar()
    assert val1 == "dept-secret-alpha"
    session1.close()  # Connection returns to pool

    # Session 2: Fresh session reusing pooled connection must NOT leak dept A
    session2 = SessionLocal()
    val2 = session2.execute(text("SELECT current_setting('app.current_department_id', true)")).scalar()
    # In PostgreSQL, SET LOCAL settings are transaction-scoped and vanish when transaction ends
    assert val2 is None or val2 == "", f"Identity leaked across pooled connection: {val2}"
    session2.close()
    engine.dispose()


def test_timetable_permissions_under_restricted_role():
    from sqlalchemy.exc import ProgrammingError
    from sqlalchemy.orm import Session
    from app.domain.models.academic import FacultySubstitution, TimetableException, TimetableSlot

    engine = create_engine(_pg_url())
    try:
        # Roll back seed data, grants and the probe role together on exit.
        with engine.connect() as conn, Session(bind=conn) as db:
            conn.execute(text("CREATE ROLE k2_schedule_probe NOSUPERUSER NOBYPASSRLS"))
            conn.execute(text("GRANT USAGE ON SCHEMA public TO k2_schedule_probe"))
            conn.execute(text("GRANT SELECT ON ALL TABLES IN SCHEMA public TO k2_schedule_probe"))
            conn.execute(text("GRANT INSERT, UPDATE, DELETE ON timetable_slots, faculty_substitutions, "
                              "timetable_exceptions TO k2_schedule_probe"))
            _seed_probe_offerings(db)
            for index in (2, 3):
                uid = f"sched-user-{index}"
                db.add(User(id=uid, email=f"{uid}@example.invalid", hashed_password="x",
                            role=UserRole.FACULTY, department_id="rls-dept-ece"))
                db.flush()
                db.add(Faculty(id=f"sched-fac-{index}", user_id=uid, employee_id=f"PROBE{index}",
                               full_name="Schedule probe", department_id="rls-dept-ece"))
            db.flush()
            for suffix, offering, original, substitute in (
                ("own", "rls-off-cse", "rls-fac-1", "sched-fac-2"),
                ("cover", "rls-off-ece", "sched-fac-2", "rls-fac-1"),
                ("other", "rls-off-ece", "sched-fac-2", "sched-fac-3"),
            ):
                slot = TimetableSlot(id=f"sched-slot-{suffix}", offering_id=offering, faculty_id=original,
                                     day_of_week={"own": 0, "cover": 1, "other": 2}[suffix], start_time="09:00", end_time="09:50")
                db.add(slot)
                db.flush()
                db.add(FacultySubstitution(id=f"sched-sub-{suffix}", offering_id=offering, slot_id=slot.id,
                                           original_faculty_id=original, substitute_faculty_id=substitute,
                                           substitution_date=date.today(), reason="Test coverage"))
                db.add(TimetableException(id=f"sched-exc-{suffix}", offering_id=offering, slot_id=slot.id,
                                          exception_date=date.today(), exception_type="CANCELLED", reason="Test"))
            db.flush()
            conn.execute(text("SET LOCAL ROLE k2_schedule_probe"))
            conn.execute(text("SET LOCAL app.current_user_id = 'rls-user-1'"))
            conn.execute(text("SET LOCAL app.current_department_id = 'rls-dept-cse'"))

            for role, visible in (
                ("FACULTY", {"own", "cover"}),
                ("SUB_ADMIN", {"own", "cover"}),
                ("ADMIN", {"own"}),
                ("STUDENT", set()),
                ("", set()),
            ):
                conn.execute(text("SELECT set_config('app.current_role', :role, true)"), {"role": role})
                for table, prefix in (("timetable_slots", "slot"), ("faculty_substitutions", "sub"),
                                      ("timetable_exceptions", "exc")):
                    ids = conn.execute(text(f"SELECT id FROM {table} WHERE id LIKE :prefix"),
                                       {"prefix": f"sched-{prefix}-%"}).scalars().all()
                    assert set(ids) == {f"sched-{prefix}-{suffix}" for suffix in visible}
                    if role in ("FACULTY", "SUB_ADMIN"):
                        for sql in (f"UPDATE {table} SET id = id", f"DELETE FROM {table}"):
                            changed = conn.execute(text(sql + " WHERE id = :id"), {"id": f"sched-{prefix}-own"})
                            assert changed.rowcount == 0

            conn.execute(text("SELECT set_config('app.current_role', 'ADMIN', true)"))
            updated = conn.execute(text("UPDATE timetable_slots SET room_code = 'A1' WHERE id = 'sched-slot-own'"))
            assert updated.rowcount == 1
            # The department cannot see the other department's room booking,
            # yet both a new weekly booking and a single replacement must conflict.
            from sqlalchemy.exc import IntegrityError
            competing_writes = (
                """INSERT INTO timetable_slots (id, offering_id, faculty_id, day_of_week, start_time, end_time, room_code)
                   VALUES ('sched-hidden-conflict', 'rls-off-cse', 'rls-fac-1', 1, '09:10', '10:00', 'lh-101')""",
                """INSERT INTO timetable_exceptions
                    (id, offering_id, slot_id, exception_date, exception_type, rescheduled_date, rescheduled_start_time,
                     rescheduled_end_time, rescheduled_room_code, reason)
                   VALUES ('sched-hidden-move','rls-off-cse','sched-slot-own','2026-08-03','RESCHEDULED',
                           '2026-08-04','09:10','10:00','LH-101','Fixture move')""",
            )
            for sql in competing_writes:
                with pytest.raises(IntegrityError) as conflict, conn.begin_nested():
                    conn.execute(text(sql))
                assert conflict.value.orig.diag.constraint_name == "k2_timetable_occupancy"
                assert conflict.value.orig.diag.message_primary == "Conflicting timetable occurrence"
            with pytest.raises(ProgrammingError, match="row-level security"), conn.begin_nested():
                conn.execute(text("UPDATE timetable_slots SET offering_id = 'rls-off-ece' WHERE id = 'sched-slot-own'"))
            conn.execute(text("SELECT set_config('app.current_role', 'FACULTY', true)"))
            with pytest.raises(ProgrammingError, match="row-level security"), conn.begin_nested():
                conn.execute(text("INSERT INTO timetable_slots "
                                  "(id, offering_id, faculty_id, day_of_week, start_time, end_time) "
                                  "VALUES ('sched-denied','rls-off-cse','rls-fac-1',1,'10:00','10:50')"))
    finally:
        engine.dispose()


def test_individual_consent_revisions_under_restricted_roles():
    from datetime import timedelta
    from sqlalchemy import insert, select
    from sqlalchemy.exc import ProgrammingError
    from sqlalchemy.orm import Session
    from app.domain.models.academic import FacultyAssignment
    from app.domain.models.student import BiometricConsentRevision as Consent, Enrollment, EnrollmentProfile, Student
    from app.services.academic_service import AcademicService
    from app.services.model_registry_service import ModelRegistryService
    from app.worker.adapters.recognizer_adapter import RecognizerAdapter
    from app.services.consent_service import NOTICE_VERSION, PURPOSE, consenting_students, current_consents, record_consent

    engine = create_engine(_pg_url())
    today = date.today()
    try:
        with engine.connect() as conn, Session(bind=conn) as db:
            _seed_probe_offerings(db)
            ModelRegistryService.seed_default_registry(db)
            for suffix in ("cse", "ece"):
                sid = f"consent-student-{suffix}"
                db.add(Student(id=sid, cohort_id=f"rls-coh-{suffix}", full_name="Consent probe", roll_number=sid))
                db.flush()
                db.add(User(id=f"consent-user-{suffix}", student_id=sid, email=f"{sid}@example.invalid",
                            hashed_password="x", role=UserRole.STUDENT))
                db.add(Enrollment(student_id=sid, offering_id=f"rls-off-{suffix}", effective_start=today))
                db.add(EnrollmentProfile(student_id=sid, model_artifact_id=RecognizerAdapter.DEFAULT_MODEL_HASH,
                                         embedding_namespace=RecognizerAdapter.DEFAULT_NAMESPACE, embedding_dimension=128,
                                         vector_data=[1.0] + [0.0] * 127, provenance_verified=True))
                record_consent(db, sid, True, f"consent-user-{suffix}", "TEST")
            db.add(FacultyAssignment(faculty_id="rls-fac-1", offering_id="rls-off-cse",
                                     start_date=today, end_date=today + timedelta(days=1), is_active=True))
            db.flush()

            def context(role, user, dept):
                for key, value in (("current_role", role), ("current_user_id", user), ("current_department_id", dept)):
                    conn.execute(text("SELECT set_config(:key, :value, true)"), {"key": f"app.{key}", "value": value})

            def visible():
                return {r.student_id for r in db.scalars(current_consents().where(Consent.student_id.like("consent-student-%")))}

            own, other = "consent-student-cse", "consent-student-ece"
            def assert_append_denied(student_id, actor):
                with pytest.raises(ProgrammingError), conn.begin_nested():
                    conn.execute(insert(Consent).values(
                        student_id=student_id, revision=99, granted=True, recorded_by=actor,
                        purpose=PURPOSE, notice_version=NOTICE_VERSION, source="TEST_DENIED",
                    ))

            conn.execute(text("SET LOCAL ROLE k2_app"))
            def faculty_pack():
                faculty = db.get(User, "rls-user-1")
                return AcademicService.get_offering_class_pack(db, "rls-off-cse", faculty)

            context("FACULTY", "rls-user-1", "rls-dept-cse")
            assert faculty_pack()["embeddings_count"] == 1
            context("STUDENT", "consent-user-cse", "")
            assert visible() == {own}
            assert_append_denied(other, "consent-user-cse")
            assert_append_denied(own, "consent-user-ece")
            record_consent(db, own, False, "consent-user-cse", "TEST_WITHDRAWAL")
            assert own not in db.scalars(consenting_students()).all()

            context("FACULTY", "rls-user-1", "rls-dept-cse")
            assert visible() == {own}
            pack = faculty_pack()
            assert pack["embeddings_count"] == 0
            assert [s["student_id"] for s in pack["students"]] == [own]
            assert_append_denied(own, "rls-user-1")
            context("FACULTY", "unassigned-faculty", "rls-dept-cse")
            assert visible() == set()

            context("ADMIN", "consent-admin", "rls-dept-ece")
            assert visible() == {other}
            record_consent(db, other, False, "consent-admin", "TEST_WITHDRAWAL")
            assert_append_denied(own, "consent-admin")

            conn.execute(text("SET LOCAL ROLE k2_worker"))
            context("WORKER", "worker", "")
            assert visible() == {own, other}
            assert {own, other}.isdisjoint(db.scalars(consenting_students()).all())
            assert_append_denied(own, "worker")
    finally:
        engine.dispose()
