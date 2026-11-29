"""PostgreSQL 16 FORCE RLS, catalog coverage, and non-superuser isolation tests."""

from datetime import date
import os
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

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
            with conn.begin_nested():
                with pytest.raises(sqlalchemy.exc.ProgrammingError) as exc_info:
                    conn.execute(
                        text(
                            "INSERT INTO attendance_sessions (id, offering_id, faculty_id, state, planned_units) "
                            "VALUES ('rls-ses-cross-ins', 'rls-off-ece', 'rls-fac-1', 'CAPTURING', 1)"
                        )
                    )
                assert "row-level security policy" in str(exc_info.value).lower()

            # Verify cross-department transfer (changing offering_id to another department) is blocked
            with conn.begin_nested():
                with pytest.raises(sqlalchemy.exc.ProgrammingError) as exc_info:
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

        with engine.connect() as conn:
            conn.execute(text("SET ROLE k2_app"))
            # Must succeed without infinite recursion or RLS violations
            user_count = conn.execute(text("SELECT count(*) FROM public.users")).scalar()
            assert isinstance(user_count, int)
            conn.execute(text("RESET ROLE"))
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
            with conn.begin_nested():
                with pytest.raises(sqlalchemy.exc.ProgrammingError) as exc_info:
                    conn.execute(text("DELETE FROM public.users WHERE id = 'test-nonexistent'"))
                assert "permission denied" in str(exc_info.value).lower()

            # Forbidden operations: DELETE from enrollment_profiles
            with conn.begin_nested():
                with pytest.raises(sqlalchemy.exc.ProgrammingError) as exc_info:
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


