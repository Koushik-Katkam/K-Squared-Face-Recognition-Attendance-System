"""Restrict timetable reads to teaching duties and writes to schedule administrators."""

from alembic import op

revision = "k2v9_schedule_rls"
down_revision = "k2v9_del_claim"
branch_labels = None
depends_on = None

ROLE = "current_setting('app.current_role', true)"
USER_ID = "nullif(current_setting('app.current_user_id', true), '')"
DEPARTMENT = "nullif(current_setting('app.current_department_id', true), '')"
FACULTY_ID = f"(SELECT f.id FROM public.faculty f WHERE f.user_id = {USER_ID})"
TEACHER = f"{ROLE} IN ('FACULTY', 'SUB_ADMIN')"
CAMPUS_ADMIN = f"{ROLE} IN ('SUPER_ADMIN', 'DEVELOPER')"
TABLES = ("faculty_substitutions", "timetable_slots", "timetable_exceptions")


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return

    # These underlying tables also FORCE RLS. Resolve the user's own faculty
    # profile and assignments as the caller, without SECURITY DEFINER functions.
    op.execute(f"""CREATE POLICY k2_schedule_faculty_lookup ON public.faculty FOR SELECT
        USING (({TEACHER} AND user_id = {USER_ID})
            OR ({ROLE} = 'ADMIN' AND department_id = {DEPARTMENT}) OR {CAMPUS_ADMIN})""")
    op.execute(f"""CREATE POLICY k2_schedule_own_assignments ON public.faculty_assignments FOR SELECT
        USING ({TEACHER} AND faculty_id = {FACULTY_ID})""")

    reads = {
        "faculty_substitutions": f"{FACULTY_ID} IN (original_faculty_id, substitute_faculty_id)",
        "timetable_slots": f"""faculty_id = {FACULTY_ID} OR EXISTS (
            SELECT 1 FROM public.faculty_substitutions s
             WHERE s.slot_id = timetable_slots.id AND s.offering_id = timetable_slots.offering_id
               AND s.substitute_faculty_id = {FACULTY_ID} AND s.status = 'APPROVED')""",
        "timetable_exceptions": f"""EXISTS (
            SELECT 1 FROM public.timetable_slots t
             WHERE t.offering_id = timetable_exceptions.offering_id AND t.faculty_id = {FACULTY_ID}
               AND (timetable_exceptions.slot_id IS NULL OR timetable_exceptions.slot_id = t.id))
            OR EXISTS (SELECT 1 FROM public.faculty_assignments a
             WHERE a.offering_id = timetable_exceptions.offering_id AND a.faculty_id = {FACULTY_ID}
               AND a.is_active AND timetable_exceptions.exception_date BETWEEN a.start_date AND a.end_date
               AND timetable_exceptions.slot_id IS NULL)
            OR EXISTS (SELECT 1 FROM public.faculty_substitutions s
             WHERE s.offering_id = timetable_exceptions.offering_id AND s.substitute_faculty_id = {FACULTY_ID}
               AND s.status = 'APPROVED' AND s.substitution_date = timetable_exceptions.exception_date
               AND (timetable_exceptions.slot_id IS NULL OR timetable_exceptions.slot_id = s.slot_id))""",
    }
    for table in TABLES:
        op.execute(f"DROP POLICY k2_schedule_access_policy ON public.{table}")
        manage = f"""{CAMPUS_ADMIN} OR ({ROLE} = 'ADMIN' AND EXISTS (
            SELECT 1 FROM public.subject_offerings o JOIN public.subjects s ON s.id = o.subject_id
             WHERE o.id = {table}.offering_id AND s.department_id = {DEPARTMENT}))"""
        op.execute(f"""CREATE POLICY k2_schedule_manage ON public.{table} FOR ALL
            USING ({manage}) WITH CHECK ({manage})""")
        op.execute(f"""CREATE POLICY k2_schedule_teach ON public.{table} FOR SELECT
            USING ({TEACHER} AND ({reads[table]}))""")


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for table in reversed(TABLES):
        op.execute(f"DROP POLICY k2_schedule_teach ON public.{table}")
        op.execute(f"DROP POLICY k2_schedule_manage ON public.{table}")
        # Preserve the previous policy name for a subsequent upgrade, while
        # keeping protected schedule data closed on rollback.
        op.execute(f"CREATE POLICY k2_schedule_access_policy ON public.{table} USING (false)")
    op.execute("DROP POLICY k2_schedule_own_assignments ON public.faculty_assignments")
    op.execute("DROP POLICY k2_schedule_faculty_lookup ON public.faculty")
