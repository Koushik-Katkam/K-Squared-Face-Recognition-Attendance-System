"""Bind attendance to its scheduled occurrence and enforce campus timetable occupancy."""

from alembic import op
import sqlalchemy as sa
from app.services.schedule_conflicts_v1 import occupancy_conflict_query

revision = "k2v9_academic_slots"
down_revision = "k2v9_privileged_mfa"
branch_labels = None
depends_on = None

TABLES = ("timetable_slots", "timetable_exceptions", "faculty_substitutions")


def ledger_policies():
    user_id = "current_setting('app.current_user_id', true)"
    teacher = "current_setting('app.current_role', true) IN ('FACULTY','SUB_ADMIN')"

    def owns(session):
        return f"""({teacher} AND EXISTS (SELECT 1 FROM public.attendance_sessions sess
            JOIN public.faculty f ON f.id = sess.faculty_id
            WHERE sess.id = {session} AND f.user_id = {user_id}))"""

    policies = []
    for table in ("attendance_units", "roster_snapshots", "attendance_records", "commit_receipts"):
        own = owns(f"{table}.session_id")
        policies.append((table, "read", f"FOR SELECT TO k2_app USING ({own})"))
        # Roster snapshots and receipts are append-only.
        check = own
        if table == "commit_receipts":
            check += f" AND committed_by_user_id = {user_id}"
        elif table == "attendance_records":
            check += f""" AND finalized_by_user_id = {user_id} AND EXISTS (
                SELECT 1 FROM public.attendance_units unit
                WHERE unit.id = attendance_records.unit_id AND unit.session_id = attendance_records.session_id)
                AND EXISTS (SELECT 1 FROM public.roster_snapshots r
                JOIN public.snapshot_student_items i ON i.snapshot_id = r.id
                WHERE r.session_id = attendance_records.session_id AND i.student_id = attendance_records.student_id)"""
        policies.append((table, "insert", f"FOR INSERT TO k2_app WITH CHECK ({check})"))
        if table in ("attendance_units", "attendance_records"):
            policies.append((table, "update", f"FOR UPDATE TO k2_app USING ({own}) WITH CHECK ({check})"))
    own_snapshot = f"EXISTS (SELECT 1 FROM public.roster_snapshots r WHERE r.id = snapshot_student_items.snapshot_id AND {owns('r.session_id')})"
    policies.extend((
        ("snapshot_student_items", "read", f"FOR SELECT TO k2_app USING ({own_snapshot})"),
        ("snapshot_student_items", "insert", f"FOR INSERT TO k2_app WITH CHECK ({own_snapshot})"),
    ))
    own_batch = owns("capture_batches.session_id")
    own_frame = f"""EXISTS (SELECT 1 FROM public.capture_batches batch
        WHERE batch.id = frames.batch_id AND {owns('batch.session_id')})"""
    own_evidence = f"""EXISTS (SELECT 1 FROM public.frames frame
        JOIN public.capture_batches batch ON batch.id = frame.batch_id
        WHERE frame.id = face_evidences.frame_id AND {owns('batch.session_id')})"""
    scoped_job_frame = """EXISTS (SELECT 1 FROM public.frames frame
        JOIN public.capture_batches batch ON batch.id = frame.batch_id
        WHERE frame.id = vision_jobs.frame_id AND batch.session_id = vision_jobs.session_id
        AND frame.status = 'QUEUED')"""
    policies.extend((
        ("capture_batches", "read", f"FOR SELECT TO k2_app USING ({own_batch})"),
        ("capture_batches", "insert", f"FOR INSERT TO k2_app WITH CHECK ({own_batch})"),
        ("frames", "read", f"FOR SELECT TO k2_app USING ({own_frame})"),
        ("frames", "insert", f"FOR INSERT TO k2_app WITH CHECK ({own_frame} AND status = 'QUEUED')"),
        ("face_evidences", "read", f"FOR SELECT TO k2_app USING ({own_evidence})"),
        ("vision_jobs", "insert", f"""FOR INSERT TO k2_app WITH CHECK (
            {owns('vision_jobs.session_id')} AND {scoped_job_frame} AND job_type = 'FRAME_DETECTION'
            AND status = 'PENDING' AND attempt_count = 0 AND worker_id IS NULL AND lease_token IS NULL
        )"""),
    ))
    audit_scope = f"""{owns('audit_events.session_id')} AND actor_id = {user_id}
        AND action IN ('ATTENDANCE_COMMITTED','POST_COMMIT_OVERRIDE','APPEAL_PROCESSED','PROPOSAL_REVIEWED')"""
    policies.extend((
        ("audit_events", "read", f"FOR SELECT TO k2_app USING ({audit_scope})"),
        ("audit_events", "insert", f"FOR INSERT TO k2_app WITH CHECK ({audit_scope})"),
    ))
    return policies


def upgrade():
    with op.batch_alter_table("attendance_sessions") as batch:
        batch.add_column(sa.Column("client_request_id", sa.String(128), nullable=True))
        batch.add_column(sa.Column("create_request_digest", sa.String(64), nullable=True))
        batch.create_unique_constraint("uq_attendance_faculty_request", ["faculty_id", "client_request_id"])
        batch.add_column(sa.Column("slot_id", sa.String(36), nullable=True))
        batch.create_foreign_key("fk_attendance_slot", "timetable_slots", ["slot_id"], ["id"])
        batch.create_unique_constraint("uq_attendance_slot_date", ["slot_id", "session_date"])
    if op.get_bind().dialect.name != "postgresql":
        return
    for table, command, predicate in ledger_policies():
        # Role provisioning precedes migrations in the production deployment.
        # Restrict policy dependencies to the API connection, including subqueries.
        op.execute(f"""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_app') THEN
                CREATE POLICY k2_faculty_ledger_{command} ON public.{table}
                    {predicate};
            END IF;
        END $$""")
    # A constrained trigger returns a generic conflict, even when RLS hides
    # another department's booking. It cannot expose rows or be called as a query.
    op.execute(f"""
        CREATE FUNCTION public.k2_check_schedule_occupancy() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
        SET row_security = off AS $$
        DECLARE
            target_offering varchar := NEW.offering_id;
            target_slot varchar;
            target_day date;
        BEGIN
            PERFORM pg_advisory_xact_lock(16308, 1);
            IF TG_TABLE_NAME = 'timetable_slots' THEN target_slot := NEW.id;
            ELSIF TG_TABLE_NAME = 'timetable_exceptions' THEN
                target_slot := NEW.slot_id; target_day := NEW.exception_date;
            ELSE target_slot := NEW.slot_id; target_day := NEW.substitution_date;
            END IF;
            IF ({occupancy_conflict_query(True)}) THEN
                RAISE EXCEPTION 'Conflicting timetable occurrence' USING
                    ERRCODE = '23P01', CONSTRAINT = 'k2_timetable_occupancy';
            END IF;
            RETURN NULL;
        END $$;
        REVOKE ALL ON FUNCTION public.k2_check_schedule_occupancy() FROM PUBLIC;
    """)
    for table in TABLES:
        op.execute(f"""CREATE TRIGGER k2_check_schedule_occupancy AFTER INSERT OR UPDATE ON public.{table}
            FOR EACH ROW EXECUTE FUNCTION public.k2_check_schedule_occupancy()""")


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        for table, command, _ in reversed(ledger_policies()):
            op.execute(f"DROP POLICY IF EXISTS k2_faculty_ledger_{command} ON public.{table}")
        for table in TABLES:
            op.execute(f"DROP TRIGGER k2_check_schedule_occupancy ON public.{table}")
        op.execute("DROP FUNCTION public.k2_check_schedule_occupancy()")
    with op.batch_alter_table("attendance_sessions") as batch:
        batch.drop_constraint("uq_attendance_slot_date", type_="unique")
        batch.drop_constraint("fk_attendance_slot", type_="foreignkey")
        batch.drop_column("slot_id")
        batch.drop_constraint("uq_attendance_faculty_request", type_="unique")
        batch.drop_column("create_request_digest")
        batch.drop_column("client_request_id")
