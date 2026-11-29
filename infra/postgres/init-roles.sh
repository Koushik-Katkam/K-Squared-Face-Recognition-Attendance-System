#!/bin/sh
# ==============================================================================
# K² FRS — PostgreSQL Least-Privilege Role Provisioning Script
# Dynamic, non-hardcoded password configuration from environment variables.
# Enforces non-superuser isolation subject to Row-Level Security (RLS).
# ==============================================================================
set -e

APP_PASSWORD="${APP_DB_PASSWORD:-$K2_APP_PASSWORD}"
WORKER_PASSWORD="${APP_DB_WORKER_PASSWORD:-$K2_WORKER_PASSWORD}"

if [ -z "$APP_PASSWORD" ] || [ -z "$WORKER_PASSWORD" ]; then
    echo "ERROR: APP_DB_PASSWORD and APP_DB_WORKER_PASSWORD must be configured." >&2
    exit 1
fi

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
    DO \$\$
    BEGIN
        -- Application Control Plane Runtime Role
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_app') THEN
            CREATE ROLE k2_app WITH LOGIN PASSWORD '$APP_PASSWORD'
                NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
        ELSE
            ALTER ROLE k2_app WITH PASSWORD '$APP_PASSWORD'
                NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
        END IF;

        -- Asynchronous Vision Worker Role
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_worker') THEN
            CREATE ROLE k2_worker WITH LOGIN PASSWORD '$WORKER_PASSWORD'
                NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
        ELSE
            ALTER ROLE k2_worker WITH PASSWORD '$WORKER_PASSWORD'
                NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
        END IF;
    END \$\$;

    -- Schema Permissions
    GRANT USAGE ON SCHEMA public TO k2_app, k2_worker;

    -- k2_app: Full application operational privileges
    GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO k2_app;
    GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO k2_app;
    ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO k2_app;
    ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO k2_app;

    -- k2_worker: Least-privilege scoped permissions (NEW-15)
    GRANT SELECT ON public.users, public.departments, public.cohorts, public.academic_years,
                    public.terms, public.subjects, public.subject_offerings, public.roster_snapshots,
                    public.snapshot_student_items, public.capture_batches, public.enrollment_profiles,
                    public.model_artifacts, public.policy_versions
    TO k2_worker;

    GRANT SELECT, INSERT, UPDATE ON public.vision_jobs, public.frames, public.face_evidences,
                                    public.worker_heartbeats, public.attendance_sessions
    TO k2_worker;

    GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO k2_worker;
EOSQL
