"""Bind enrollment submissions to the student's recorded consent revision."""

from alembic import op
import sqlalchemy as sa

revision = "k2v9_privacy_rights"
down_revision = "k2v9_academic_slots"
branch_labels = None
depends_on = None


def upgrade():
    # Legacy submissions remain unbound until the student submits a new grant.
    op.add_column("enrollment_submissions", sa.Column("consent_revision", sa.Integer(), nullable=True))
    if op.get_bind().dialect.name != "postgresql":
        return
    own = """current_setting('app.current_role', true) = 'STUDENT' AND EXISTS (
        SELECT 1 FROM students s JOIN users u ON u.student_id = s.id
        WHERE u.id = current_setting('app.current_user_id', true)
          AND s.roll_number = enrollment_submissions.roll_number
          AND s.cohort_id = enrollment_submissions.cohort_id AND s.is_active)"""
    granted = """EXISTS (SELECT 1 FROM biometric_consent_revisions r JOIN students s ON s.id = r.student_id
        WHERE s.roll_number = enrollment_submissions.roll_number AND r.revision = consent_revision
          AND r.granted AND r.recorded_by = current_setting('app.current_user_id', true))"""
    pending = f"({own}) AND ({granted}) AND status = 'PENDING_REVIEW' AND consent_acknowledged"
    # Only the API login uses these policies. Worker deletion policies must
    # remain usable without permissions to query the student/consent tables.
    op.execute(f"""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_app') THEN
            CREATE POLICY k2_self_submit ON enrollment_submissions FOR INSERT TO k2_app
                WITH CHECK ({pending});
            CREATE POLICY k2_self_resubmit ON enrollment_submissions FOR UPDATE TO k2_app
                USING (({own}) AND status IN ('PENDING_REVIEW','RECAPTURE_REQUIRED'))
                WITH CHECK ({pending});
            CREATE POLICY k2_self_submit_event ON outbox_events FOR INSERT TO k2_app WITH CHECK (
                current_setting('app.current_role', true) = 'STUDENT' AND channel = 'global:admin'
                AND event_type = 'ENROLLMENT_SUBMITTED' AND NOT is_published
                AND payload::jsonb = jsonb_build_object('submission_id', payload ->> 'submission_id')
                AND EXISTS (SELECT 1 FROM enrollment_submissions s WHERE s.id = payload ->> 'submission_id'
                            AND s.status = 'PENDING_REVIEW'));
        END IF;
    END $$""")


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP POLICY IF EXISTS k2_self_submit_event ON outbox_events")
        op.execute("DROP POLICY IF EXISTS k2_self_resubmit ON enrollment_submissions")
        op.execute("DROP POLICY IF EXISTS k2_self_submit ON enrollment_submissions")
    op.drop_column("enrollment_submissions", "consent_revision")
