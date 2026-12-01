"""Record separately revocable sign-in sessions."""

from alembic import op
import sqlalchemy as sa

revision = "k2v9_auth_sessions"
down_revision = "k2v9_auth_scope"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "auth_sessions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("account_version", sa.Integer(), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_refreshed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
    )
    op.create_index("idx_auth_sessions_user_expiry", "auth_sessions", ["user_id", "expires_at"])
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("ALTER TABLE public.auth_sessions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.auth_sessions FORCE ROW LEVEL SECURITY")
    actor = "nullif(current_setting('app.current_user_id', true), '')"
    role = "current_setting('app.current_role', true)"
    dept = "nullif(current_setting('app.current_department_id', true), '')"
    scope = f"""(
        user_id = {actor}
        OR {role} = 'SUPER_ADMIN'
        OR ({role} = 'ADMIN' AND EXISTS (
            SELECT 1 FROM public.users account
            WHERE account.id = auth_sessions.user_id AND account.department_id = {dept}
              AND account.role NOT IN ('DEVELOPER', 'SUPER_ADMIN')
        ))
    )"""
    op.execute(f"""
        CREATE POLICY auth_sessions_read ON public.auth_sessions FOR SELECT
        USING (current_user = 'k2_app' AND {scope})
    """)
    op.execute(f"""
        CREATE POLICY auth_sessions_create ON public.auth_sessions FOR INSERT
        WITH CHECK (current_user = 'k2_app' AND user_id = {actor})
    """)
    op.execute(f"""
        CREATE POLICY auth_sessions_update ON public.auth_sessions FOR UPDATE
        USING (current_user = 'k2_app' AND {scope})
        WITH CHECK (current_user = 'k2_app' AND {scope})
    """)
    op.execute(f"""
        CREATE POLICY auth_session_audit ON public.audit_events FOR INSERT WITH CHECK (
            current_user = 'k2_app' AND actor_id = {actor} AND action = 'USER_SESSION_REVOKED'
        )
    """)
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_app') THEN
                REVOKE ALL ON public.auth_sessions FROM k2_app;
                GRANT SELECT, INSERT ON public.auth_sessions TO k2_app;
                GRANT UPDATE (generation, last_refreshed_at, revoked_at) ON public.auth_sessions TO k2_app;
            END IF;
        END $$
    """)


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP POLICY auth_session_audit ON public.audit_events")
    op.drop_table("auth_sessions")
