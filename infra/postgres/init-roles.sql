-- =============================================================================
-- K² FRS — PostgreSQL Least-Privilege Role Separation
-- Ensures application runtime roles (k2_app, k2_worker) are non-superusers
-- subject to Row-Level Security (RLS) and FORCE RLS policies.
-- In production, roles and credentials must be provisioned via init-roles.sh
-- or explicitly set via secure institutional secrets management.
-- =============================================================================

DO $$
BEGIN
    -- Application Control Plane Runtime Role
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_app') THEN
        CREATE ROLE k2_app
            NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
    END IF;

    -- Asynchronous Vision Worker Role
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_worker') THEN
        CREATE ROLE k2_worker
            NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
    END IF;
END $$;

-- Schema Permissions
GRANT USAGE ON SCHEMA public TO k2_app, k2_worker;

-- k2_app: Application Control Plane CRUD
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO k2_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO k2_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO k2_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO k2_app;

-- k2_worker: Least-Privilege Scoped Permissions (NEW-15)
GRANT SELECT ON public.users, public.departments, public.cohorts, public.academic_years,
                public.terms, public.subjects, public.subject_offerings, public.roster_snapshots,
                public.snapshot_student_items, public.capture_batches, public.enrollment_profiles,
                public.model_artifacts, public.policy_versions
TO k2_worker;

GRANT SELECT, INSERT, UPDATE ON public.vision_jobs, public.frames, public.face_evidences,
                                public.worker_heartbeats, public.attendance_sessions
TO k2_worker;

GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO k2_worker;
