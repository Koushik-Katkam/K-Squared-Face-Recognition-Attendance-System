#!/bin/sh
# ==============================================================================
# K² FRS — PostgreSQL Least-Privilege Role Provisioning Script
# Dynamic, non-hardcoded password configuration from environment variables.
# Enforces non-superuser isolation subject to Row-Level Security (RLS).
# Runs during PostgreSQL initialization before application tables exist.
# ==============================================================================
set -e

APP_PASSWORD="${APP_DB_PASSWORD:-$K2_APP_PASSWORD}"
WORKER_PASSWORD="${APP_DB_WORKER_PASSWORD:-$K2_WORKER_PASSWORD}"

if [ -z "$APP_PASSWORD" ] || [ -z "$WORKER_PASSWORD" ]; then
    echo "ERROR: APP_DB_PASSWORD and APP_DB_WORKER_PASSWORD must be configured." >&2
    exit 1
fi

# Use psql with literal-escaped variables (:'app_pwd') to safely set passwords
psql -v ON_ERROR_STOP=1 \
     -v app_pwd="$APP_PASSWORD" \
     -v worker_pwd="$WORKER_PASSWORD" \
     -v target_db="$POSTGRES_DB" \
     --username "$POSTGRES_USER" \
     --dbname "$POSTGRES_DB" <<-'EOSQL'
    DO $$
    BEGIN
        -- Application Control Plane Runtime Role
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_app') THEN
            CREATE ROLE k2_app WITH LOGIN
                NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
        END IF;

        -- Asynchronous Vision Worker Role
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_worker') THEN
            CREATE ROLE k2_worker WITH LOGIN
                NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
        END IF;
    END $$;

    -- Set passwords securely via ALTER ROLE with escaped literal
    ALTER ROLE k2_app WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION PASSWORD :'app_pwd';
    ALTER ROLE k2_worker WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION PASSWORD :'worker_pwd';

    -- Database connection privileges
    GRANT CONNECT ON DATABASE :"target_db" TO k2_app, k2_worker;

    -- Schema Permissions (safe before tables exist)
    REVOKE CREATE ON SCHEMA public FROM k2_app;
    GRANT USAGE ON SCHEMA public TO k2_app;
    GRANT USAGE ON SCHEMA public TO k2_worker;

    -- Default Privileges: Automatically grant rights to future tables created by migrations
    ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO k2_app;
    ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO k2_app;
EOSQL
