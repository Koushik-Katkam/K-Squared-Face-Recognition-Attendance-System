"""add worker_heartbeats table for honest readiness and metrics

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-11-28 15:30:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


revision: str = "b2c3d4e5f6a7"
down_revision: Union[str, None] = "a1b2c3d4e5f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "worker_heartbeats" not in inspector.get_table_names():
        op.create_table(
            "worker_heartbeats",
            sa.Column("worker_id", sa.String(length=100), nullable=False),
            sa.Column("status", sa.String(length=30), nullable=False, server_default="STARTING"),
            sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("models_verified", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("detector_hash", sa.String(length=64), nullable=True),
            sa.Column("recognizer_hash", sa.String(length=64), nullable=True),
            sa.Column("processed_jobs_count", sa.Integer(), nullable=False, server_default="0"),
            sa.PrimaryKeyConstraint("worker_id"),
        )
        op.create_index("ix_worker_heartbeats_last_heartbeat_at", "worker_heartbeats", ["last_heartbeat_at"], unique=False)

    if bind.dialect.name == "postgresql":
        op.execute("ALTER TABLE IF EXISTS public.worker_heartbeats ENABLE ROW LEVEL SECURITY;")
        op.execute("""
            DO $$
            BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
                    IF NOT EXISTS (
                        SELECT 1 FROM pg_policies WHERE tablename = 'worker_heartbeats' AND policyname = 'service_role_all'
                    ) THEN
                        CREATE POLICY service_role_all ON public.worker_heartbeats FOR ALL TO service_role USING (true) WITH CHECK (true);
                    END IF;
                END IF;
            END $$;
        """)


def downgrade() -> None:
    op.drop_index("ix_worker_heartbeats_last_heartbeat_at", table_name="worker_heartbeats")
    op.drop_table("worker_heartbeats")
