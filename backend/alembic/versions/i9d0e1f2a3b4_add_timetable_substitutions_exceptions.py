"""Add timetable_slots, faculty_substitutions, and timetable_exceptions tables with RLS.

Revision ID: i9d0e1f2a3b4
Revises: h8c9d0e1f2a3
Create Date: 2026-11-30 13:20:00.000000
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


revision: str = "i9d0e1f2a3b4"
down_revision: Union[str, None] = "h8c9d0e1f2a3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(table_name: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    return table_name in inspector.get_table_names()


def upgrade() -> None:
    if not _table_exists("timetable_slots"):
        op.create_table(
            "timetable_slots",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("offering_id", sa.String(length=36), sa.ForeignKey("subject_offerings.id"), nullable=False),
            sa.Column("class_group_id", sa.String(length=36), sa.ForeignKey("authorized_class_groups.id"), nullable=True),
            sa.Column("faculty_id", sa.String(length=36), sa.ForeignKey("faculty.id"), nullable=False),
            sa.Column("day_of_week", sa.Integer(), nullable=False),
            sa.Column("start_time", sa.String(length=10), nullable=False),
            sa.Column("end_time", sa.String(length=10), nullable=False),
            sa.Column("room_code", sa.String(length=50), nullable=False, server_default="LH-101"),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("idx_timetable_offering_day", "timetable_slots", ["offering_id", "day_of_week", "is_active"])
        op.create_index("idx_timetable_faculty_day", "timetable_slots", ["faculty_id", "day_of_week", "is_active"])

    if not _table_exists("faculty_substitutions"):
        op.create_table(
            "faculty_substitutions",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("offering_id", sa.String(length=36), sa.ForeignKey("subject_offerings.id"), nullable=False),
            sa.Column("slot_id", sa.String(length=36), sa.ForeignKey("timetable_slots.id"), nullable=True),
            sa.Column("original_faculty_id", sa.String(length=36), sa.ForeignKey("faculty.id"), nullable=False),
            sa.Column("substitute_faculty_id", sa.String(length=36), sa.ForeignKey("faculty.id"), nullable=False),
            sa.Column("substitution_date", sa.Date(), nullable=False),
            sa.Column("reason", sa.String(length=255), nullable=False),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="APPROVED"),
            sa.Column("approved_by_user_id", sa.String(length=36), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("idx_substitution_lookup", "faculty_substitutions", ["substitute_faculty_id", "offering_id", "substitution_date", "status"])

    if not _table_exists("timetable_exceptions"):
        op.create_table(
            "timetable_exceptions",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("offering_id", sa.String(length=36), sa.ForeignKey("subject_offerings.id"), nullable=False),
            sa.Column("slot_id", sa.String(length=36), sa.ForeignKey("timetable_slots.id"), nullable=True),
            sa.Column("exception_date", sa.Date(), nullable=False),
            sa.Column("exception_type", sa.String(length=20), nullable=False),
            sa.Column("rescheduled_date", sa.Date(), nullable=True),
            sa.Column("rescheduled_start_time", sa.String(length=10), nullable=True),
            sa.Column("rescheduled_end_time", sa.String(length=10), nullable=True),
            sa.Column("rescheduled_room_code", sa.String(length=50), nullable=True),
            sa.Column("reason", sa.String(length=255), nullable=False),
            sa.Column("created_by_user_id", sa.String(length=36), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("idx_exception_offering_date", "timetable_exceptions", ["offering_id", "exception_date"])

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(
            """
            DO $$
            DECLARE tbl text;
            BEGIN
                FOREACH tbl IN ARRAY ARRAY['timetable_slots', 'faculty_substitutions', 'timetable_exceptions']
                LOOP
                    EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY;', tbl);
                    EXECUTE format('ALTER TABLE public.%I FORCE ROW LEVEL SECURITY;', tbl);
                    EXECUTE format('DROP POLICY IF EXISTS k2_schedule_access_policy ON public.%I;', tbl);
                    EXECUTE format(
                        'CREATE POLICY k2_schedule_access_policy ON public.%I FOR ALL USING (
                            current_setting(''app.bypass_rls'', true) = ''on''
                            OR current_setting(''app.current_role'', true) IN (''DEVELOPER'', ''SUPER_ADMIN'', ''WORKER'')
                            OR EXISTS (
                                SELECT 1 FROM public.subject_offerings so
                                JOIN public.subjects sub ON sub.id = so.subject_id
                                WHERE so.id = %I.offering_id
                                  AND (
                                      sub.department_id = current_setting(''app.current_department_id'', true)
                                      OR current_setting(''app.current_role'', true) IN (''FACULTY'', ''SUB_ADMIN'')
                                  )
                            )
                        );',
                        tbl, tbl
                    );
                    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_app') THEN
                        EXECUTE format('GRANT SELECT, INSERT, UPDATE ON public.%I TO k2_app;', tbl);
                    END IF;
                END LOOP;
            END $$;
            """
        )


def downgrade() -> None:
    for tbl in ("timetable_exceptions", "faculty_substitutions", "timetable_slots"):
        if _table_exists(tbl):
            op.drop_table(tbl)
