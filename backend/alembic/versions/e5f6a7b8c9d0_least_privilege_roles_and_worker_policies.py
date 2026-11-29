"""Add least-privilege role policies, authentication bootstrap select, and worker RLS lifecycle.

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-11-29 12:45:00.000000
"""

from alembic import op

revision = "e5f6a7b8c9d0"
down_revision = "d4e5f6a7b8c9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    # 0. Table-specific permissions applied safely after table creation (NEW-15)
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO k2_app;
                GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO k2_app;
            END IF;

            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_worker') THEN
                GRANT SELECT ON public.users, public.departments, public.cohorts, public.academic_years,
                                public.terms, public.subjects, public.subject_offerings, public.roster_snapshots,
                                public.snapshot_student_items, public.capture_batches, public.enrollment_profiles,
                                public.model_artifacts, public.policy_versions
                TO k2_worker;

                GRANT SELECT, INSERT, UPDATE ON public.vision_jobs, public.frames, public.face_evidences,
                                                public.worker_heartbeats, public.attendance_sessions
                TO k2_worker;

                GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO k2_worker;
            END IF;
        END $$;
        """
    )

    # 1. Allow k2_app to SELECT from users for authentication bootstrapping (NEW-16)
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_policies
                WHERE schemaname = 'public' AND tablename = 'users' AND policyname = 'k2_app_users_select'
            ) THEN
                CREATE POLICY k2_app_users_select ON public.users
                FOR SELECT
                USING (
                    current_user = 'k2_app'
                    OR current_setting('app.current_role', true) IS NOT NULL
                    OR current_setting('app.bypass_rls', true) = 'on'
                );
            END IF;
        END $$;
        """
    )

    # 2. Worker RLS policies (NEW-17)
    worker_policies = [
        ("worker_heartbeats", "k2_worker_heartbeats_all", "FOR ALL USING (current_user = 'k2_worker' OR current_setting('app.current_role', true) = 'WORKER') WITH CHECK (current_user = 'k2_worker' OR current_setting('app.current_role', true) = 'WORKER')"),
        ("vision_jobs", "k2_worker_jobs_all", "FOR ALL USING (current_user = 'k2_worker' OR current_setting('app.current_role', true) = 'WORKER') WITH CHECK (current_user = 'k2_worker' OR current_setting('app.current_role', true) = 'WORKER')"),
        ("frames", "k2_worker_frames_all", "FOR ALL USING (current_user = 'k2_worker' OR current_setting('app.current_role', true) = 'WORKER') WITH CHECK (current_user = 'k2_worker' OR current_setting('app.current_role', true) = 'WORKER')"),
        ("capture_batches", "k2_worker_batches_select", "FOR SELECT USING (current_user = 'k2_worker' OR current_setting('app.current_role', true) = 'WORKER')"),
        ("face_evidences", "k2_worker_evidences_all", "FOR ALL USING (current_user = 'k2_worker' OR current_setting('app.current_role', true) = 'WORKER') WITH CHECK (current_user = 'k2_worker' OR current_setting('app.current_role', true) = 'WORKER')"),
        ("enrollment_profiles", "k2_worker_profiles_select", "FOR SELECT USING (current_user = 'k2_worker' OR current_setting('app.current_role', true) = 'WORKER')"),
        ("roster_snapshots", "k2_worker_roster_select", "FOR SELECT USING (current_user = 'k2_worker' OR current_setting('app.current_role', true) = 'WORKER')"),
        ("snapshot_student_items", "k2_worker_items_select", "FOR SELECT USING (current_user = 'k2_worker' OR current_setting('app.current_role', true) = 'WORKER')"),
        ("attendance_sessions", "k2_worker_sessions_all", "FOR ALL USING (current_user = 'k2_worker' OR current_setting('app.current_role', true) = 'WORKER') WITH CHECK (current_user = 'k2_worker' OR current_setting('app.current_role', true) = 'WORKER')"),
        ("users", "k2_worker_sysadmin_select", "FOR SELECT USING ((current_user = 'k2_worker' OR current_setting('app.current_role', true) = 'WORKER') AND role IN ('SUPER_ADMIN', 'DEVELOPER'))"),
    ]

    for table, pol_name, pol_def in worker_policies:
        op.execute(
            f"""
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_policies
                    WHERE schemaname = 'public' AND tablename = '{table}' AND policyname = '{pol_name}'
                ) THEN
                    CREATE POLICY {pol_name} ON public.{table}
                    {pol_def};
                END IF;
            END $$;
            """
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    worker_policies = [
        ("users", "k2_worker_sysadmin_select"),
        ("attendance_sessions", "k2_worker_sessions_all"),
        ("snapshot_student_items", "k2_worker_items_select"),
        ("roster_snapshots", "k2_worker_roster_select"),
        ("enrollment_profiles", "k2_worker_profiles_select"),
        ("face_evidences", "k2_worker_evidences_all"),
        ("capture_batches", "k2_worker_batches_select"),
        ("frames", "k2_worker_frames_all"),
        ("vision_jobs", "k2_worker_jobs_all"),
        ("worker_heartbeats", "k2_worker_heartbeats_all"),
        ("users", "k2_app_users_select"),
    ]
    for table, pol_name in worker_policies:
        op.execute(f"DROP POLICY IF EXISTS {pol_name} ON public.{table};")
