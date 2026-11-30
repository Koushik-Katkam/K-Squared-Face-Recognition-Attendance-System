"""Give the API read access to the operational facts its readiness probe needs."""

from alembic import op

revision = "k2v9_runtime_health"
down_revision = "k2v9_schedule_rls"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("""CREATE POLICY k2_app_readiness_models ON public.model_artifacts FOR SELECT
        USING (current_user = 'k2_app' AND approval_status = 'APPROVED')""")
    op.execute("""CREATE POLICY k2_app_readiness_workers ON public.worker_heartbeats FOR SELECT
        USING (current_user = 'k2_app')""")
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_app') THEN
            REVOKE CREATE ON SCHEMA public FROM k2_app;
            GRANT SELECT ON public.worker_heartbeats, public.model_artifacts TO k2_app;
        END IF;
    END $$""")


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP POLICY k2_app_readiness_models ON public.model_artifacts")
        op.execute("DROP POLICY k2_app_readiness_workers ON public.worker_heartbeats")
