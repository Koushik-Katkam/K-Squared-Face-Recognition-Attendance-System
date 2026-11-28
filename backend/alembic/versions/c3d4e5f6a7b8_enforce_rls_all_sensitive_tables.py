"""reconcile schema parity and enforce postgresql row level security

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-11-28 16:30:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


revision: str = "c3d4e5f6a7b8"
down_revision: Union[str, None] = "b2c3d4e5f6a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PROTECTED_TABLES = [
    "attendance_appeals",
    "attendance_records",
    "attendance_sessions",
    "attendance_units",
    "audit_events",
    "authorized_class_groups",
    "capture_batches",
    "class_group_member_cohorts",
    "commit_receipts",
    "enrollment_profiles",
    "enrollment_submissions",
    "enrollments",
    "face_evidences",
    "faculty",
    "faculty_assignments",
    "frames",
    "roster_snapshots",
    "snapshot_student_items",
    "students",
    "users",
    "vision_jobs",
]


def _add_model_tracking_columns(table_name: str, inspector) -> None:
    cols = {col["name"] for col in inspector.get_columns(table_name)}
    with op.batch_alter_table(table_name) as batch_op:
        if "model_version" not in cols:
            batch_op.add_column(
                sa.Column(
                    "model_version",
                    sa.String(length=100),
                    nullable=True,
                    server_default="yunet_2023mar_sface_2021dec",
                )
            )
        if "calibration_threshold" not in cols:
            batch_op.add_column(
                sa.Column(
                    "calibration_threshold",
                    sa.Float(),
                    nullable=True,
                    server_default="0.363",
                )
            )


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    # 1. Create attendance_appeals table if missing from earlier migrations
    if "attendance_appeals" not in existing_tables:
        op.create_table(
            "attendance_appeals",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("student_id", sa.String(length=36), sa.ForeignKey("students.id"), nullable=False),
            sa.Column("session_id", sa.String(length=36), sa.ForeignKey("attendance_sessions.id"), nullable=False),
            sa.Column("unit_id", sa.String(length=36), sa.ForeignKey("attendance_units.id"), nullable=False),
            sa.Column("reason", sa.String(length=500), nullable=False),
            sa.Column("evidence_path", sa.String(length=500), nullable=True),
            sa.Column("status", sa.String(length=30), nullable=False, server_default="PENDING"),
            sa.Column("review_notes", sa.String(length=500), nullable=True),
            sa.Column("reviewed_by_user_id", sa.String(length=36), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_attendance_appeals_status", "attendance_appeals", ["status"], unique=False)
        op.create_index("idx_appeal_student_status", "attendance_appeals", ["student_id", "status"], unique=False)
        op.create_index("idx_appeal_session_unit", "attendance_appeals", ["session_id", "unit_id"], unique=False)

    # 2. Reconcile model_version and calibration_threshold columns on sessions & commit receipts
    if "attendance_sessions" in existing_tables:
        _add_model_tracking_columns("attendance_sessions", inspector)
    if "commit_receipts" in existing_tables:
        _add_model_tracking_columns("commit_receipts", inspector)

    # 3. Enforce PostgreSQL Row-Level Security across all protected tables
    if bind.dialect.name == "postgresql":
        for table in PROTECTED_TABLES:
            op.execute(f"ALTER TABLE IF EXISTS public.{table} ENABLE ROW LEVEL SECURITY;")
            op.execute(
                f"""
                DO $$
                BEGIN
                    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
                        IF NOT EXISTS (
                            SELECT 1 FROM pg_policies WHERE tablename = '{table}' AND policyname = 'service_role_all'
                        ) THEN
                            CREATE POLICY service_role_all ON public.{table} FOR ALL TO service_role USING (true) WITH CHECK (true);
                        END IF;
                    END IF;
                END $$;
                """
            )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if bind.dialect.name == "postgresql":
        for table in PROTECTED_TABLES:
            op.execute(f"DROP POLICY IF EXISTS service_role_all ON public.{table};")
            op.execute(f"ALTER TABLE IF EXISTS public.{table} DISABLE ROW LEVEL SECURITY;")

    for tbl in ("commit_receipts", "attendance_sessions"):
        if tbl in existing_tables:
            cols = {col["name"] for col in inspector.get_columns(tbl)}
            with op.batch_alter_table(tbl) as batch_op:
                if "calibration_threshold" in cols:
                    batch_op.drop_column("calibration_threshold")
                if "model_version" in cols:
                    batch_op.drop_column("model_version")

    if "attendance_appeals" in existing_tables:
        op.drop_index("idx_appeal_session_unit", table_name="attendance_appeals")
        op.drop_index("idx_appeal_student_status", table_name="attendance_appeals")
        op.drop_index("ix_attendance_appeals_status", table_name="attendance_appeals")
        op.drop_table("attendance_appeals")
