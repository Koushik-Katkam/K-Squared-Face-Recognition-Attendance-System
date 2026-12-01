"""Scope event production, ordered relay and replay to institutional channels."""
from alembic import op

revision = "k2v9_durable_outbox"
down_revision = "k2v9_privacy_rights"
branch_labels = None
depends_on = None

APP = "current_user = 'k2_app'"
ROLE = "current_setting('app.current_role', true)"
UID = "current_setting('app.current_user_id', true)"
DEPT = "current_setting('app.current_department_id', true)"
STAFF = f"{ROLE} IN ('FACULTY','SUB_ADMIN','ADMIN')"
RELAY = f"{APP} AND {ROLE} = 'OUTBOX_RELAY'"
OWN_USER = f"""(channel = 'user:' || {UID} OR ({ROLE} = 'STUDENT' AND EXISTS (
    SELECT 1 FROM users u WHERE u.id = {UID} AND channel = 'user:' || u.student_id)))"""
DEPARTMENT = f"channel = 'department:' || {DEPT}"
SESSION = f"""EXISTS (
    SELECT 1 FROM attendance_sessions s
    JOIN subject_offerings o ON o.id = s.offering_id
    JOIN subjects subject ON subject.id = o.subject_id
    WHERE channel = 'session:' || s.id AND (
        ({ROLE} IN ('ADMIN','SUB_ADMIN') AND subject.department_id = {DEPT})
        OR EXISTS (SELECT 1 FROM faculty f WHERE f.id = s.faculty_id AND f.user_id = {UID})
    )
)"""
VISIBLE = f"""({ROLE} = 'SUPER_ADMIN' OR {OWN_USER} OR ({STAFF} AND ({DEPARTMENT} OR {SESSION})))"""
WRITABLE = f"""({VISIBLE} OR
    ({ROLE} = 'STUDENT' AND {DEPARTMENT} AND event_type IN ('ATTENDANCE_APPEALED','CORRECTION_SUBMITTED'))
    OR ({STAFF} AND channel = 'global:admin' AND event_type IN ('ENROLLMENT_SUBMITTED','ENROLLMENT_DECIDED'))
    OR ({ROLE} IN ('ADMIN','SUB_ADMIN','FACULTY') AND event_type IN ('ATTENDANCE_APPEAL_REVIEWED','CORRECTION_REVIEWED')
        AND EXISTS (SELECT 1 FROM students s JOIN cohorts c ON c.id = s.cohort_id
                    WHERE channel = 'user:' || s.id AND c.department_id = {DEPT})))"""


def upgrade():
    op.create_index("ix_outbox_published_cursor", "outbox_events", ["published_at", "id"])
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(f"CREATE POLICY outbox_read ON outbox_events FOR SELECT USING ({RELAY} OR ({APP} AND {VISIBLE}))")
    op.execute(f"""CREATE POLICY outbox_write ON outbox_events FOR INSERT
        WITH CHECK ({APP} AND NOT is_published AND published_at IS NULL AND {WRITABLE})""")
    op.execute(f"CREATE POLICY outbox_dispatch ON outbox_events FOR UPDATE USING ({RELAY}) WITH CHECK ({RELAY})")
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_app') THEN
        ALTER POLICY outbox_read ON outbox_events TO k2_app;
        ALTER POLICY outbox_write ON outbox_events TO k2_app;
        ALTER POLICY outbox_dispatch ON outbox_events TO k2_app;
        REVOKE ALL ON outbox_events FROM k2_app;
        GRANT SELECT, INSERT, UPDATE(is_published, published_at) ON outbox_events TO k2_app;
    END IF; END $$""")
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_worker') THEN
        GRANT INSERT ON outbox_events TO k2_worker;
        CREATE POLICY worker_frame_event ON outbox_events FOR INSERT TO k2_worker WITH CHECK (
            current_setting('app.current_role', true) = 'WORKER'
            AND NOT is_published AND published_at IS NULL AND event_type IN ('FRAME_PROCESSED','PROPOSAL_READY')
            AND EXISTS (SELECT 1 FROM vision_jobs j WHERE j.worker_id = current_setting('app.current_user_id', true)
                        AND j.status IN ('RUNNING','LEASED') AND j.lease_expires_at > clock_timestamp()
                        AND channel = 'session:' || j.session_id AND payload->>'frame_id' = j.frame_id)
        );
    END IF; END $$""")


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP POLICY IF EXISTS worker_frame_event ON outbox_events")
        op.execute("""DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_worker') THEN
            REVOKE INSERT ON outbox_events FROM k2_worker;
        END IF; END $$""")
        for policy in ("outbox_dispatch", "outbox_write", "outbox_read"):
            op.execute(f"DROP POLICY {policy} ON outbox_events")
        op.execute("""DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_app') THEN
            REVOKE UPDATE(is_published, published_at) ON outbox_events FROM k2_app;
            GRANT SELECT, INSERT, UPDATE, DELETE ON outbox_events TO k2_app;
        END IF; END $$""")
    op.drop_index("ix_outbox_published_cursor", table_name="outbox_events")
