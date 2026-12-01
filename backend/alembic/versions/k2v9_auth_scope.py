"""Scope runtime account access and credential updates."""

from alembic import op

revision = "k2v9_auth_scope"
down_revision = "k2v9_runtime_health"
branch_labels = None
depends_on = None

ACTOR = "nullif(current_setting('app.current_user_id', true), '')"
ROLE = "current_setting('app.current_role', true)"
DEPARTMENT = "nullif(current_setting('app.current_department_id', true), '')"
ACCOUNT_SCOPE = f"""(
    id = {ACTOR}
    OR {ROLE} = 'SUPER_ADMIN'
    OR ({ROLE} = 'ADMIN' AND department_id = {DEPARTMENT}
        AND role NOT IN ('SUPER_ADMIN', 'DEVELOPER'))
)"""


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("""
        UPDATE public.users AS account SET student_id = student.id
        FROM public.students AS student
        WHERE account.role = 'STUDENT' AND account.student_id IS NULL
          AND student.institutional_email = account.email
    """)
    op.execute("DROP POLICY IF EXISTS k2_app_users_select ON public.users")
    op.execute(f"""
        CREATE POLICY k2_account_read ON public.users FOR SELECT USING (
            current_user = 'k2_app' AND (
                {ACCOUNT_SCOPE}
                OR email = nullif(current_setting('app.login_email', true), '')
                OR firebase_uid = nullif(current_setting('app.login_firebase_uid', true), '')
            )
        )
    """)
    op.execute(f"""
        CREATE POLICY k2_account_update ON public.users FOR UPDATE
        USING (current_user = 'k2_app' AND {ACCOUNT_SCOPE})
        WITH CHECK (current_user = 'k2_app' AND {ACCOUNT_SCOPE})
    """)
    op.execute(f"""
        CREATE POLICY k2_account_audit ON public.audit_events FOR INSERT WITH CHECK (
            current_user = 'k2_app' AND actor_id = {ACTOR}
            AND action IN ('USER_STATUS_CHANGED', 'USER_SESSIONS_REVOKED', 'FIREBASE_IDENTITY_LINKED')
        )
    """)
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_app') THEN
                REVOKE UPDATE ON public.users FROM k2_app;
                GRANT UPDATE (firebase_uid, hashed_password, token_version, is_active, updated_at)
                    ON public.users TO k2_app;
            END IF;
        END $$
    """)


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("DROP POLICY k2_account_audit ON public.audit_events")
    op.execute("DROP POLICY k2_account_update ON public.users")
    op.execute("DROP POLICY k2_account_read ON public.users")
    op.execute("""
        CREATE POLICY k2_app_users_select ON public.users FOR SELECT USING (
            current_user = 'k2_app'
            OR current_setting('app.current_role', true) IS NOT NULL
            OR current_setting('app.bypass_rls', true) = 'on'
        )
    """)
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_app') THEN
                GRANT UPDATE ON public.users TO k2_app;
            END IF;
        END $$
    """)
