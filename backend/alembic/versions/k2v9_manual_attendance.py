"""Track explicit photo-free attendance review without changing historic sessions."""

from alembic import op
import sqlalchemy as sa

revision = "k2v9_manual_attendance"
down_revision = "k2v9_durable_outbox"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("attendance_sessions", sa.Column(
        "manual_review", sa.Boolean(), nullable=False, server_default=sa.false(),
    ))


def downgrade():
    op.drop_column("attendance_sessions", "manual_review")
