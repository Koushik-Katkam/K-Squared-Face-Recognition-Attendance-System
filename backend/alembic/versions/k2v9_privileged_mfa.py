"""Add privileged session assurance and restrict technical operator access."""

from alembic import op
import sqlalchemy as sa

revision = "k2v9_privileged_mfa"
down_revision = "k2v9_stream_tickets"
branch_labels = None
depends_on = None

INSTITUTIONAL_TABLES = (
    "account_grants", "academic_years", "attendance_appeals", "attendance_records",
    "attendance_sessions", "attendance_units", "authorized_class_groups",
    "biometric_consent_revisions", "biometric_deletion_records", "capture_batches",
    "class_group_member_cohorts", "cohorts", "commit_receipts", "departments",
    "enrollment_profiles", "enrollment_submissions", "enrollments", "face_evidences",
    "faculty", "faculty_assignments", "faculty_substitutions", "frames",
    "outbox_events", "roster_snapshots", "snapshot_student_items", "stream_tickets",
    "student_data_corrections", "students", "subject_offerings", "subjects",
    "terms", "timetable_exceptions", "timetable_slots", "vision_jobs",
)
INSTITUTIONAL_ACTOR = (
    "(current_user <> 'k2_app' OR current_setting('app.current_role', true) IS DISTINCT FROM 'DEVELOPER')"
)


def upgrade():
    op.add_column("auth_sessions", sa.Column("mfa_verified_at", sa.DateTime(timezone=True)))
    op.create_table(
        "mfa_credentials",
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("encrypted_secret", sa.String(512), nullable=False),
        sa.Column("pending_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("enrolled_at", sa.DateTime(timezone=True)),
        sa.Column("last_step", sa.BigInteger()),
        sa.Column("recovery_hashes", sa.JSON(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
    )
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("ALTER TABLE public.mfa_credentials ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.mfa_credentials FORCE ROW LEVEL SECURITY")
    binding = "current_user = 'k2_app' AND user_id = current_setting('app.current_user_id', true)"
    op.execute(f"""
        CREATE POLICY mfa_credentials_owner ON public.mfa_credentials FOR ALL
        USING ({binding}) WITH CHECK ({binding})
    """)
    op.execute("""
        CREATE POLICY mfa_account_audit ON public.audit_events FOR INSERT WITH CHECK (
            current_user = 'k2_app' AND actor_id = current_setting('app.current_user_id', true)
            AND action IN ('MFA_ENROLLED', 'MFA_RECOVERY_USED', 'MFA_RECOVERY_REPLACED', 'USER_PASSWORD_CHANGED')
        )
    """)
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_app') THEN
                REVOKE ALL ON public.mfa_credentials FROM k2_app;
                GRANT SELECT, INSERT, UPDATE ON public.mfa_credentials TO k2_app;
            END IF;
        END $$
    """)
    for table in INSTITUTIONAL_TABLES:
        op.execute(f"""
            CREATE POLICY institutional_actor_only ON public.{table} AS RESTRICTIVE FOR ALL
            USING ({INSTITUTIONAL_ACTOR}) WITH CHECK ({INSTITUTIONAL_ACTOR})
        """)
    op.execute(f"""
        CREATE POLICY operator_own_account ON public.users AS RESTRICTIVE FOR ALL
        USING ({INSTITUTIONAL_ACTOR} OR id = current_setting('app.current_user_id', true))
        WITH CHECK ({INSTITUTIONAL_ACTOR} OR id = current_setting('app.current_user_id', true))
    """)
    op.execute(f"""
        CREATE POLICY institutional_audit_read ON public.audit_events AS RESTRICTIVE FOR SELECT
        USING ({INSTITUTIONAL_ACTOR})
    """)
    op.execute(f"""
        CREATE POLICY operator_account_audit ON public.audit_events AS RESTRICTIVE FOR INSERT
        WITH CHECK ({INSTITUTIONAL_ACTOR} OR (
            actor_id = current_setting('app.current_user_id', true) AND action IN
            ('MFA_ENROLLED', 'MFA_RECOVERY_USED', 'MFA_RECOVERY_REPLACED', 'USER_PASSWORD_CHANGED',
             'USER_SESSION_REVOKED', 'FIREBASE_IDENTITY_LINKED')
        ))
    """)


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP POLICY operator_account_audit ON public.audit_events")
        op.execute("DROP POLICY institutional_audit_read ON public.audit_events")
        op.execute("DROP POLICY operator_own_account ON public.users")
        for table in INSTITUTIONAL_TABLES:
            op.execute(f"DROP POLICY institutional_actor_only ON public.{table}")
        op.execute("DROP POLICY mfa_account_audit ON public.audit_events")
    op.drop_table("mfa_credentials")
    op.drop_column("auth_sessions", "mfa_verified_at")
