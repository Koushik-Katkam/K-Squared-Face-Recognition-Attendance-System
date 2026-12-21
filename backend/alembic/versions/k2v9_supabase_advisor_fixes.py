"""Fix Supabase Security & Performance Advisor findings.

1. Revoke EXECUTE on SECURITY DEFINER trigger function `public.k2_check_schedule_occupancy()`
   from PUBLIC, anon, and authenticated (trigger runs as function owner).
2. Add explicit fail-closed deny policies for anon/authenticated on internal tables
   that have FORCE RLS enabled with zero policies:
   - public.ai_agent_evaluation_benchmarks
   - public.alembic_version
   - public.policy_versions
3. Add missing covering B-tree indexes on 9 foreign keys flagged by Supabase Advisor:
   - account_grants(issued_by)
   - biometric_deletion_records(requested_by_user_id)
   - faculty_substitutions(approved_by_user_id, offering_id, original_faculty_id, slot_id)
   - timetable_exceptions(created_by_user_id, slot_id)
   - timetable_slots(class_group_id)
"""

from alembic import op
import sqlalchemy as sa

revision = "k2v9_supabase_advisor_fixes"
down_revision = "k2v9_prod_fk_indexes"
branch_labels = None
depends_on = None

_DENY_POLICY_TABLES = (
    "ai_agent_evaluation_benchmarks",
    "alembic_version",
    "policy_versions",
)

_NEW_FK_INDEXES = (
    ("ix_account_grants_issued_by", "account_grants", ["issued_by"]),
    ("ix_biometric_deletion_records_requested_by_user_id", "biometric_deletion_records", ["requested_by_user_id"]),
    ("ix_faculty_substitutions_approved_by_user_id", "faculty_substitutions", ["approved_by_user_id"]),
    ("ix_faculty_substitutions_offering_id", "faculty_substitutions", ["offering_id"]),
    ("ix_faculty_substitutions_original_faculty_id", "faculty_substitutions", ["original_faculty_id"]),
    ("ix_faculty_substitutions_slot_id", "faculty_substitutions", ["slot_id"]),
    ("ix_timetable_exceptions_created_by_user_id", "timetable_exceptions", ["created_by_user_id"]),
    ("ix_timetable_exceptions_slot_id", "timetable_exceptions", ["slot_id"]),
    ("ix_timetable_slots_class_group_id", "timetable_slots", ["class_group_id"]),
)


def _existing_indexes(inspector, table: str) -> set[str]:
    try:
        return {ix["name"] for ix in inspector.get_indexes(table)}
    except sa.exc.NoSuchTableError:
        return set()


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    for name, table, columns in _NEW_FK_INDEXES:
        if inspector.has_table(table) and name not in _existing_indexes(inspector, table):
            op.create_index(name, table, columns, unique=False)

    if bind.dialect.name != "postgresql":
        return

    # 1. Revoke EXECUTE on SECURITY DEFINER trigger function from PUBLIC, anon, and authenticated.
    op.execute(
        """
        DO $$
        BEGIN
            IF to_regprocedure('public.k2_check_schedule_occupancy()') IS NOT NULL THEN
                REVOKE ALL ON FUNCTION public.k2_check_schedule_occupancy() FROM PUBLIC;
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                    REVOKE ALL ON FUNCTION public.k2_check_schedule_occupancy() FROM anon;
                END IF;
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                    REVOKE ALL ON FUNCTION public.k2_check_schedule_occupancy() FROM authenticated;
                END IF;
            END IF;
        END $$;
        """
    )

    # 2. Add explicit fail-closed deny policies on internal RLS tables with no policies.
    for table in _DENY_POLICY_TABLES:
        policy_name = f"deny_client_{table}"
        op.execute(
            f"""
            DO $$
            DECLARE
                target_roles text[] := ARRAY[]::text[];
            BEGIN
                IF to_regclass('public.{table}') IS NULL THEN
                    RETURN;
                END IF;
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                    target_roles := array_append(target_roles, 'anon');
                END IF;
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                    target_roles := array_append(target_roles, 'authenticated');
                END IF;
                IF array_length(target_roles, 1) IS NULL THEN
                    RETURN;
                END IF;
                IF NOT EXISTS (
                    SELECT 1 FROM pg_policies
                    WHERE schemaname = 'public' AND tablename = '{table}' AND policyname = '{policy_name}'
                ) THEN
                    EXECUTE format(
                        'CREATE POLICY %I ON public.%I FOR ALL TO %s USING (false) WITH CHECK (false)',
                        '{policy_name}',
                        '{table}',
                        array_to_string(target_roles, ', ')
                    );
                END IF;
            END $$;
            """
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if bind.dialect.name == "postgresql":
        for table in _DENY_POLICY_TABLES:
            policy_name = f"deny_client_{table}"
            op.execute(
                f"""
                DO $$
                BEGIN
                    IF to_regclass('public.{table}') IS NOT NULL THEN
                        EXECUTE format('DROP POLICY IF EXISTS %I ON public.%I', '{policy_name}', '{table}');
                    END IF;
                END $$;
                """
            )
        # Intentionally do NOT re-grant EXECUTE on SECURITY DEFINER trigger function to PUBLIC/anon/authenticated.

    for name, table, _columns in reversed(_NEW_FK_INDEXES):
        if inspector.has_table(table) and name in _existing_indexes(inspector, table):
            op.drop_index(name, table_name=table)
