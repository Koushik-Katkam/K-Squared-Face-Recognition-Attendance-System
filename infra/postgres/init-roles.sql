-- =============================================================================
-- K² FRS — PostgreSQL Least-Privilege Role Separation
-- Ensures application runtime roles (k2_app, k2_worker) are non-superusers
-- subject to Row-Level Security (RLS) and FORCE RLS policies.
-- In production, roles and credentials must be provisioned via init-roles.sh
-- or explicitly set via secure institutional secrets management.
-- Table-specific grants are applied by Alembic migrations once tables exist.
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

-- Schema Permissions (Safe before tables exist)
REVOKE CREATE ON SCHEMA public FROM k2_app;
GRANT USAGE ON SCHEMA public TO k2_app;
GRANT USAGE ON SCHEMA public TO k2_worker;

-- Default privileges for future tables created by migrations
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO k2_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO k2_app;
