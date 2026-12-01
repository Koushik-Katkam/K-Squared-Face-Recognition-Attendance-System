"""Track and consume event-stream tickets across API processes."""

from alembic import op
import sqlalchemy as sa

revision = "k2v9_stream_tickets"
down_revision = "k2v9_account_grants"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "stream_tickets",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("idx_stream_tickets_expiry", "stream_tickets", ["user_id", "expires_at"])
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("ALTER TABLE public.stream_tickets ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.stream_tickets FORCE ROW LEVEL SECURITY")
    op.execute("""
        CREATE POLICY stream_tickets_own ON public.stream_tickets FOR ALL
        USING (current_user = 'k2_app' AND user_id = current_setting('app.current_user_id', true))
        WITH CHECK (current_user = 'k2_app' AND user_id = current_setting('app.current_user_id', true))
    """)
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_app') THEN
                REVOKE ALL ON public.stream_tickets FROM k2_app;
                GRANT SELECT, INSERT, DELETE ON public.stream_tickets TO k2_app;
            END IF;
        END $$
    """)


def downgrade():
    op.drop_table("stream_tickets")
