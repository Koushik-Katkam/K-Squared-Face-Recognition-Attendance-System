"""Add expiring, one-time account setup and recovery grants."""

from alembic import op
import sqlalchemy as sa

revision = "k2v9_account_grants"
down_revision = "k2v9_auth_sessions"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "account_grants",
        sa.Column("digest", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("account_version", sa.Integer(), nullable=False),
        sa.Column("purpose", sa.String(16), nullable=False),
        sa.Column("issued_by", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("purpose IN ('SETUP', 'RECOVERY')", name="ck_account_grant_purpose"),
    )
    op.create_index("idx_account_grants_user_expiry", "account_grants", ["user_id", "expires_at"])
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("ALTER TABLE public.account_grants ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.account_grants FORCE ROW LEVEL SECURITY")
    actor = "nullif(current_setting('app.current_user_id', true), '')"
    key = "nullif(current_setting('app.account_grant_digest', true), '')"
    role = "current_setting('app.current_role', true)"
    dept = "nullif(current_setting('app.current_department_id', true), '')"
    manage = f"""(
        {role} = 'SUPER_ADMIN'
        OR ({role} = 'ADMIN' AND EXISTS (
            SELECT 1 FROM public.users account
            WHERE account.id = account_grants.user_id AND account.department_id = {dept}
              AND account.role NOT IN ('ADMIN', 'DEVELOPER', 'SUPER_ADMIN')
        ))
    )"""
    op.execute(f"""
        CREATE POLICY account_grants_read ON public.account_grants FOR SELECT
        USING (current_user = 'k2_app' AND (digest = {key} OR ({manage} AND issued_by = {actor})))
    """)
    op.execute(f"""
        CREATE POLICY account_grants_issue ON public.account_grants FOR INSERT
        WITH CHECK (current_user = 'k2_app' AND {manage} AND issued_by = {actor})
    """)
    op.execute(f"""
        CREATE POLICY account_grants_consume ON public.account_grants FOR UPDATE
        USING (current_user = 'k2_app' AND digest = {key} AND consumed_at IS NULL)
        WITH CHECK (current_user = 'k2_app' AND digest = {key} AND consumed_at IS NOT NULL)
    """)
    op.execute(f"""
        CREATE POLICY invited_accounts_insert ON public.users FOR INSERT
        WITH CHECK (current_user = 'k2_app' AND role IN ('FACULTY', 'SUB_ADMIN', 'STUDENT', 'ADMIN')
            AND NOT is_active AND (
                {role} = 'SUPER_ADMIN'
                OR ({role} = 'ADMIN' AND role <> 'ADMIN' AND department_id = {dept})
            ))
    """)
    op.execute(f"""
        CREATE POLICY invited_faculty_insert ON public.faculty FOR INSERT
        WITH CHECK (current_user = 'k2_app' AND ({role} = 'SUPER_ADMIN'
            OR ({role} = 'ADMIN' AND department_id = {dept}))
            AND EXISTS (
                SELECT 1 FROM public.users account WHERE account.id = faculty.user_id
                    AND account.department_id = faculty.department_id AND NOT account.is_active
                    AND account.role IN ('FACULTY', 'SUB_ADMIN')
            ))
    """)
    op.execute(f"""
        CREATE POLICY account_grant_audit ON public.audit_events FOR INSERT WITH CHECK (
            current_user = 'k2_app' AND actor_id = {actor}
            AND action IN ('ACCOUNT_GRANT_ISSUED', 'ACCOUNT_GRANT_REDEEMED')
        )
    """)
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_app') THEN
                REVOKE ALL ON public.account_grants FROM k2_app;
                GRANT SELECT, INSERT ON public.account_grants TO k2_app;
                GRANT UPDATE (consumed_at) ON public.account_grants TO k2_app;
            END IF;
        END $$
    """)


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP POLICY account_grant_audit ON public.audit_events")
        op.execute("DROP POLICY invited_faculty_insert ON public.faculty")
        op.execute("DROP POLICY invited_accounts_insert ON public.users")
    op.drop_table("account_grants")
