"""Force RLS on all sensitive, catalog, and model registry tables.

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-11-28 22:15:00.000000
"""

from alembic import op


revision = "d4e5f6a7b8c9"
down_revision = "c3d4e5f6a7b8"
branch_labels = None
depends_on = None


ALL_SENSITIVE_AND_CATALOG_TABLES = [
    # Previously protected transactional/biometric tables
    "users",
    "faculty",
    "faculty_assignments",
    "students",
    "authorized_class_groups",
    "class_group_member_cohorts",
    "enrollments",
    "enrollment_profiles",
    "enrollment_submissions",
    "biometric_deletion_records",
    "attendance_sessions",
    "attendance_units",
    "roster_snapshots",
    "snapshot_student_items",
    "capture_batches",
    "frames",
    "face_evidences",
    "attendance_records",
    "attendance_appeals",
    "commit_receipts",
    "audit_events",
    "vision_jobs",
    "outbox_events",
    "worker_heartbeats",
    "student_data_corrections",
    "alembic_version",
    # Previously omitted catalog & model-registry tables (DB-02)
    "departments",
    "cohorts",
    "academic_years",
    "terms",
    "subjects",
    "subject_offerings",
    "model_artifacts",
    "policy_versions",
]


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    for table in ALL_SENSITIVE_AND_CATALOG_TABLES:
        op.execute(f"ALTER TABLE IF EXISTS public.{table} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE IF EXISTS public.{table} FORCE ROW LEVEL SECURITY;")
        op.execute(
            f"""
            DO $$
            BEGIN
                IF EXISTS (
                    SELECT 1 FROM information_schema.tables
                    WHERE table_schema = 'public' AND table_name = '{table}'
                )
                AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role')
                AND NOT EXISTS (
                    SELECT 1 FROM pg_policies
                    WHERE schemaname = 'public' AND tablename = '{table}' AND policyname = 'service_role_all'
                ) THEN
                    CREATE POLICY service_role_all ON public.{table}
                    FOR ALL TO service_role USING (true) WITH CHECK (true);
                END IF;
            END $$;
            """
        )

    # Allow authenticated/scoped app roles to read catalog lookup tables (fail-closed when unset)
    for cat_table in ("departments", "cohorts", "academic_years", "terms", "subjects", "subject_offerings"):
        op.execute(
            f"""
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_policies
                    WHERE schemaname = 'public' AND tablename = '{cat_table}' AND policyname = 'k2_catalog_authenticated_select'
                ) THEN
                    CREATE POLICY k2_catalog_authenticated_select ON public.{cat_table}
                    FOR SELECT
                    USING (
                        current_setting('app.bypass_rls', true) = 'on'
                        OR (current_setting('app.current_role', true) IS NOT NULL AND current_setting('app.current_role', true) <> '')
                        OR (current_setting('app.current_department_id', true) IS NOT NULL AND current_setting('app.current_department_id', true) <> '')
                    );
                END IF;
            END $$;
            """
        )

    # Department-scoped isolation for non-owner app roles when app.current_department_id is set
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_policies
                WHERE schemaname = 'public' AND tablename = 'attendance_sessions' AND policyname = 'k2_dept_isolation_sessions'
            ) THEN
                CREATE POLICY k2_dept_isolation_sessions ON public.attendance_sessions
                FOR ALL
                USING (
                    current_setting('app.current_role', true) IN ('DEVELOPER', 'SUPER_ADMIN', 'WORKER')
                    OR current_setting('app.bypass_rls', true) = 'on'
                    OR (
                        current_setting('app.current_department_id', true) IS NOT NULL
                        AND current_setting('app.current_department_id', true) <> ''
                        AND EXISTS (
                            SELECT 1 FROM public.subject_offerings so
                            JOIN public.subjects subj ON subj.id = so.subject_id
                            WHERE so.id = attendance_sessions.offering_id
                              AND subj.department_id = current_setting('app.current_department_id', true)
                        )
                    )
                )
                WITH CHECK (
                    current_setting('app.current_role', true) IN ('DEVELOPER', 'SUPER_ADMIN', 'WORKER')
                    OR current_setting('app.bypass_rls', true) = 'on'
                    OR (
                        current_setting('app.current_department_id', true) IS NOT NULL
                        AND current_setting('app.current_department_id', true) <> ''
                        AND EXISTS (
                            SELECT 1 FROM public.subject_offerings so
                            JOIN public.subjects subj ON subj.id = so.subject_id
                            WHERE so.id = attendance_sessions.offering_id
                              AND subj.department_id = current_setting('app.current_department_id', true)
                        )
                    )
                );
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute("DROP POLICY IF EXISTS k2_dept_isolation_sessions ON public.attendance_sessions;")
    for cat_table in ("departments", "cohorts", "academic_years", "terms", "subjects", "subject_offerings"):
        op.execute(f"DROP POLICY IF EXISTS k2_catalog_authenticated_select ON public.{cat_table};")
    for table in ALL_SENSITIVE_AND_CATALOG_TABLES:
        op.execute(f"ALTER TABLE IF EXISTS public.{table} NO FORCE ROW LEVEL SECURITY;")
