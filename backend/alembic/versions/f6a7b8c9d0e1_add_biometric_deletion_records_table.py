"""Add biometric_deletion_records table with force RLS and audit policies.

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2026-11-29 17:42:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


revision: str = "f6a7b8c9d0e1"
down_revision: Union[str, None] = "e5f6a7b8c9d0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "biometric_deletion_records" not in inspector.get_table_names():
        op.create_table(
            "biometric_deletion_records",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("student_id", sa.String(length=36), sa.ForeignKey("students.id"), nullable=False),
            sa.Column("roll_number", sa.String(length=50), nullable=False),
            sa.Column("target_type", sa.String(length=50), nullable=False),
            sa.Column("target_id", sa.String(length=64), nullable=False),
            sa.Column("storage_path", sa.String(length=500), nullable=False),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="PENDING"),
            sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="5"),
            sa.Column("last_error", sa.String(length=500), nullable=True),
            sa.Column("requested_by_user_id", sa.String(length=36), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("confirmed_deleted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            "idx_biometric_del_status_attempt",
            "biometric_deletion_records",
            ["status", "attempt_count"],
            unique=False,
        )
        op.create_index(
            "idx_biometric_del_student",
            "biometric_deletion_records",
            ["student_id"],
            unique=False,
        )
        op.create_index(
            "ix_biometric_deletion_records_roll_number",
            "biometric_deletion_records",
            ["roll_number"],
            unique=False,
        )
        op.create_index(
            "ix_biometric_deletion_records_status",
            "biometric_deletion_records",
            ["status"],
            unique=False,
        )

    if bind.dialect.name == "postgresql":
        op.execute("ALTER TABLE IF EXISTS public.biometric_deletion_records ENABLE ROW LEVEL SECURITY;")
        op.execute("ALTER TABLE IF EXISTS public.biometric_deletion_records FORCE ROW LEVEL SECURITY;")
        op.execute(
            """
            DO $$
            BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
                    IF NOT EXISTS (
                        SELECT 1 FROM pg_policies
                        WHERE schemaname = 'public' AND tablename = 'biometric_deletion_records' AND policyname = 'service_role_all'
                    ) THEN
                        CREATE POLICY service_role_all ON public.biometric_deletion_records
                        FOR ALL TO service_role USING (true) WITH CHECK (true);
                    END IF;
                END IF;

                IF NOT EXISTS (
                    SELECT 1 FROM pg_policies
                    WHERE schemaname = 'public' AND tablename = 'biometric_deletion_records' AND policyname = 'k2_admin_biometric_del_policy'
                ) THEN
                    CREATE POLICY k2_admin_biometric_del_policy ON public.biometric_deletion_records
                    FOR ALL
                    USING (
                        current_setting('app.bypass_rls', true) = 'on'
                        OR current_setting('app.current_role', true) IN ('DEVELOPER', 'SUPER_ADMIN', 'ADMIN', 'WORKER')
                    )
                    WITH CHECK (
                        current_setting('app.bypass_rls', true) = 'on'
                        OR current_setting('app.current_role', true) IN ('DEVELOPER', 'SUPER_ADMIN', 'ADMIN', 'WORKER')
                    );
                END IF;

                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_app') THEN
                    GRANT SELECT, INSERT, UPDATE, DELETE ON public.biometric_deletion_records TO k2_app;
                END IF;
            END $$;
            """
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP POLICY IF EXISTS k2_admin_biometric_del_policy ON public.biometric_deletion_records;")
        op.execute("DROP POLICY IF EXISTS service_role_all ON public.biometric_deletion_records;")

    op.drop_index("ix_biometric_deletion_records_status", table_name="biometric_deletion_records")
    op.drop_index("ix_biometric_deletion_records_roll_number", table_name="biometric_deletion_records")
    op.drop_index("idx_biometric_del_student", table_name="biometric_deletion_records")
    op.drop_index("idx_biometric_del_status_attempt", table_name="biometric_deletion_records")
    op.drop_table("biometric_deletion_records")
