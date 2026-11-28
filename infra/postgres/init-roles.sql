-- =============================================================================
-- K² FRS — PostgreSQL Least-Privilege Role Separation
-- Ensures application runtime roles (k2_app, k2_worker) are non-superusers
-- subject to Row-Level Security (RLS) and FORCE RLS policies.
-- =============================================================================

DO $$
BEGIN
    -- Application Control Plane Runtime Role
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_app') THEN
        CREATE ROLE k2_app WITH LOGIN PASSWORD 'k2_app_secure_pass'
            NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
    END IF;

    -- Asynchronous Vision Worker Role
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_worker') THEN
        CREATE ROLE k2_worker WITH LOGIN PASSWORD 'k2_worker_secure_pass'
            NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
    END IF;
END $$;

-- Schema and Table Permissions
GRANT USAGE ON SCHEMA public TO k2_app, k2_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO k2_app, k2_worker;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO k2_app, k2_worker;

-- Sequence Permissions
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO k2_app, k2_worker;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO k2_app, k2_worker;
