"""Permit global:sync directory events in outbox_events RLS policies."""

from alembic import op

revision = "k2v9_sync_outbox_rls"
down_revision = "k2v9_student_sync_updated_at"
branch_labels = None
depends_on = None

U = "(SELECT current_user)"
ROLE = "(SELECT current_setting('app.current_role', true))"
UID_RAW = "(SELECT current_setting('app.current_user_id', true))"
DEPT_RAW = "(SELECT current_setting('app.current_department_id', true))"


def _if_pg_role(role: str, statements: list[str]) -> None:
    quoted = "; ".join(s.replace("'", "''") for s in statements)
    op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN EXECUTE '{quoted}'; END IF; END $$;")


def _outbox_predicates(include_global_sync: bool) -> tuple[str, str]:
    outbox_staff = f"{ROLE} IN ('FACULTY','SUB_ADMIN','ADMIN')"
    outbox_own = f"""(channel = 'user:' || {UID_RAW} OR ({ROLE} = 'STUDENT' AND EXISTS (
        SELECT 1 FROM public.users u WHERE u.id = {UID_RAW} AND channel = 'user:' || u.student_id
    )))"""
    outbox_dept = f"channel = 'department:' || {DEPT_RAW}"
    outbox_sess = f"""EXISTS (
        SELECT 1 FROM public.attendance_sessions s
        JOIN public.subject_offerings o ON o.id = s.offering_id
        JOIN public.subjects subject ON subject.id = o.subject_id
        WHERE channel = 'session:' || s.id AND (
            ({ROLE} IN ('ADMIN','SUB_ADMIN') AND subject.department_id = {DEPT_RAW})
            OR EXISTS (SELECT 1 FROM public.faculty f WHERE f.id = s.faculty_id AND f.user_id = {UID_RAW})
        )
    )"""
    global_sync = (
        f" OR ({ROLE} IN ('FACULTY','SUB_ADMIN','ADMIN','DEVELOPER','SUPER_ADMIN') "
        f"AND channel = 'global:sync' AND event_type = 'STUDENT_DIRECTORY_SYNC_REQUIRED')"
        if include_global_sync
        else ""
    )
    outbox_visible = f"({ROLE} = 'SUPER_ADMIN' OR {outbox_own} OR ({outbox_staff} AND ({outbox_dept} OR {outbox_sess})){global_sync})"
    outbox_writable = f"""({outbox_visible}
        OR ({ROLE} = 'STUDENT' AND {outbox_dept} AND event_type IN ('ATTENDANCE_APPEALED','CORRECTION_SUBMITTED'))
        OR ({outbox_staff} AND channel = 'global:admin' AND event_type IN ('ENROLLMENT_SUBMITTED','ENROLLMENT_DECIDED'))
        OR ({ROLE} IN ('ADMIN','SUB_ADMIN','FACULTY') AND event_type IN ('ATTENDANCE_APPEAL_REVIEWED','CORRECTION_REVIEWED')
            AND EXISTS (SELECT 1 FROM public.students s JOIN public.cohorts c ON c.id = s.cohort_id
                        WHERE channel = 'user:' || s.id AND c.department_id = {DEPT_RAW}))
    )"""
    return outbox_visible, outbox_writable


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return

    outbox_app = f"{U} = 'k2_app'"
    outbox_relay = f"{outbox_app} AND {ROLE} = 'OUTBOX_RELAY'"
    outbox_visible, outbox_writable = _outbox_predicates(include_global_sync=True)

    op.execute("DROP POLICY IF EXISTS outbox_read ON public.outbox_events")
    op.execute("DROP POLICY IF EXISTS outbox_write ON public.outbox_events")
    op.execute(f"CREATE POLICY outbox_read ON public.outbox_events FOR SELECT TO PUBLIC USING ({outbox_relay} OR ({outbox_app} AND {outbox_visible}))")
    op.execute(f"CREATE POLICY outbox_write ON public.outbox_events FOR INSERT TO PUBLIC WITH CHECK ({outbox_app} AND NOT is_published AND published_at IS NULL AND {outbox_writable})")
    _if_pg_role("k2_app", [
        "ALTER POLICY outbox_read ON public.outbox_events TO k2_app",
        "ALTER POLICY outbox_write ON public.outbox_events TO k2_app",
    ])


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return

    outbox_app = f"{U} = 'k2_app'"
    outbox_relay = f"{outbox_app} AND {ROLE} = 'OUTBOX_RELAY'"
    outbox_visible, outbox_writable = _outbox_predicates(include_global_sync=False)

    op.execute("DROP POLICY IF EXISTS outbox_read ON public.outbox_events")
    op.execute("DROP POLICY IF EXISTS outbox_write ON public.outbox_events")
    op.execute(f"CREATE POLICY outbox_read ON public.outbox_events FOR SELECT TO PUBLIC USING ({outbox_relay} OR ({outbox_app} AND {outbox_visible}))")
    op.execute(f"CREATE POLICY outbox_write ON public.outbox_events FOR INSERT TO PUBLIC WITH CHECK ({outbox_app} AND NOT is_published AND published_at IS NULL AND {outbox_writable})")
    _if_pg_role("k2_app", [
        "ALTER POLICY outbox_read ON public.outbox_events TO k2_app",
        "ALTER POLICY outbox_write ON public.outbox_events TO k2_app",
    ])
