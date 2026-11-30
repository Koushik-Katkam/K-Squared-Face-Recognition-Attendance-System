"""Fence biometric deletion completions and support classroom frame deletion intents."""
from alembic import op
import sqlalchemy as sa

revision = "k2v9_del_claim"
down_revision = "j0e1f2a3b4c5"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("biometric_deletion_records") as batch:
        batch.add_column(sa.Column("claim_token", sa.String(36), nullable=True))
        batch.create_check_constraint("ck_del_student_or_frame", "student_id IS NOT NULL OR target_type = 'RAW_FRAME'")
        # A classroom frame belongs to a capture batch, rather than an individual.
        batch.alter_column("student_id", existing_type=sa.String(36), nullable=True)
        batch.alter_column("storage_path", existing_type=sa.String(500), type_=sa.String(512))
    if op.get_bind().dialect.name != "postgresql":
        return

    role = "current_setting('app.current_role', true)"
    actor = "current_setting('app.current_user_id', true)"
    own_id = f"(SELECT u.student_id FROM users u WHERE u.id = {actor} AND u.role = 'STUDENT')"
    self_student = f"({role} = 'STUDENT' AND id = {own_id})"
    # SELECT FOR UPDATE used to serialize consent revisions needs an UPDATE
    # USING policy; WITH CHECK false prevents student data edits through it.
    privileged = f"{role} IN ('DEVELOPER', 'SUPER_ADMIN')"
    op.execute(f"CREATE POLICY k2_withdraw_student_read ON students FOR SELECT USING ({self_student} OR {privileged})")
    op.execute(f"CREATE POLICY k2_withdraw_student_lock ON students FOR UPDATE USING ({self_student} OR {privileged}) WITH CHECK (false)")
    op.execute(f"CREATE POLICY k2_unused_student_delete ON students FOR DELETE USING ({privileged})")
    own_profile = f"({role} = 'STUDENT' AND student_id = {own_id})"
    op.execute(f"CREATE POLICY k2_withdraw_profile_read ON enrollment_profiles FOR SELECT USING ({own_profile})")
    op.execute(f"""CREATE POLICY k2_withdraw_profile_wipe ON enrollment_profiles FOR UPDATE
        USING ({own_profile}) WITH CHECK ({own_profile} AND NOT is_active AND vector_data::jsonb = '[]'::jsonb)""")
    own_submission = f"""({role} = 'STUDENT' AND EXISTS (
        SELECT 1 FROM students s WHERE s.id = {own_id} AND s.roll_number = enrollment_submissions.roll_number
    ))"""
    op.execute(f"""CREATE POLICY k2_withdraw_submission_read ON enrollment_submissions FOR SELECT
        USING ({own_submission} OR {privileged})""")
    op.execute(f"""CREATE POLICY k2_withdraw_submission ON enrollment_submissions FOR UPDATE
        USING ({own_submission}) WITH CHECK (
            {own_submission} AND status = 'WITHDRAWN' AND NOT consent_acknowledged
            AND (left(photo_storage_path, 15) = '[PENDING_PURGE_' OR left(photo_storage_path, 17) = '[CONFIRMED_PURGED')
        )""")
    op.execute(f"""CREATE POLICY k2_withdraw_consent_audit ON audit_events FOR INSERT
        WITH CHECK ({role} = 'STUDENT' AND actor_id = {actor} AND action = 'POST_COMMIT_OVERRIDE'
            AND session_id IS NULL AND after_state ->> 'student_id' = {own_id})""")
    op.execute("""
        CREATE POLICY k2_student_request_portrait_deletion ON biometric_deletion_records
        FOR INSERT WITH CHECK (
            current_setting('app.current_role', true) = 'STUDENT'
            AND target_type = 'ENROLLMENT_PORTRAIT' AND status = 'PENDING'
            AND requested_by_user_id = current_setting('app.current_user_id', true)
            AND EXISTS (
                SELECT 1 FROM users u JOIN students s ON s.id = u.student_id
                JOIN enrollment_submissions e ON e.roll_number = s.roll_number
                WHERE u.id = requested_by_user_id AND s.id = biometric_deletion_records.student_id
                  AND e.id = target_id AND e.photo_storage_path = storage_path
            )
        )
    """)
    # PostgreSQL checks permissions on relations referenced by every applicable
    # policy, even when its role predicate is false. Keep worker processing
    # independent of student and enrollment read grants.
    for table, policy in (
        ("biometric_deletion_records", "k2_admin_biometric_del_policy"),
        ("biometric_deletion_records", "k2_student_request_portrait_deletion"),
        ("enrollment_submissions", "k2_withdraw_submission_read"),
        ("enrollment_submissions", "k2_withdraw_submission"),
        ("enrollment_profiles", "k2_withdraw_profile_read"),
        ("enrollment_profiles", "k2_withdraw_profile_wipe"),
        ("audit_events", "k2_withdraw_consent_audit"),
    ):
        op.execute(f"""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_app') THEN
                ALTER POLICY {policy} ON {table} TO k2_app;
            END IF;
        END $$""")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_worker') THEN
                CREATE POLICY k2_worker_del_process ON biometric_deletion_records FOR ALL
                    TO k2_worker USING (true) WITH CHECK (true);
                GRANT SELECT (id, photo_storage_path), UPDATE (photo_storage_path)
                    ON enrollment_submissions TO k2_worker;
                CREATE POLICY k2_worker_portrait_read ON enrollment_submissions
                    FOR SELECT TO k2_worker USING (EXISTS (
                        SELECT 1 FROM biometric_deletion_records d WHERE d.target_id = enrollment_submissions.id
                        AND d.target_type = 'ENROLLMENT_PORTRAIT' AND d.status = 'CONFIRMED'
                    ));
                CREATE POLICY k2_worker_portrait_marker ON enrollment_submissions
                    FOR UPDATE TO k2_worker USING (EXISTS (
                        SELECT 1 FROM biometric_deletion_records d WHERE d.target_id = enrollment_submissions.id
                        AND d.target_type = 'ENROLLMENT_PORTRAIT' AND d.status = 'CONFIRMED'
                    )) WITH CHECK (photo_storage_path LIKE '[CONFIRMED_PURGED%');
                GRANT INSERT ON audit_events TO k2_worker;
                CREATE POLICY k2_worker_retention_audit ON audit_events FOR INSERT TO k2_worker
                    WITH CHECK (action = 'DATA_PURGE_EXECUTED');
            END IF;
        END $$;
    """)


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        for table, policy in (
            ("students", "k2_withdraw_student_read"), ("students", "k2_withdraw_student_lock"),
            ("students", "k2_unused_student_delete"), ("enrollment_profiles", "k2_withdraw_profile_read"),
            ("enrollment_profiles", "k2_withdraw_profile_wipe"),
            ("enrollment_submissions", "k2_withdraw_submission_read"),
            ("enrollment_submissions", "k2_withdraw_submission"),
            ("audit_events", "k2_withdraw_consent_audit"),
        ):
            op.execute(f"DROP POLICY IF EXISTS {policy} ON {table}")
        op.execute("DROP POLICY IF EXISTS k2_student_request_portrait_deletion ON biometric_deletion_records")
        op.execute("ALTER POLICY k2_admin_biometric_del_policy ON biometric_deletion_records TO PUBLIC")
        op.execute("DROP POLICY IF EXISTS k2_worker_del_process ON biometric_deletion_records")
        op.execute("DROP POLICY IF EXISTS k2_worker_portrait_read ON enrollment_submissions")
        op.execute("DROP POLICY IF EXISTS k2_worker_portrait_marker ON enrollment_submissions")
        op.execute("DROP POLICY IF EXISTS k2_worker_retention_audit ON audit_events")
        op.execute("""
            DO $$ BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_worker') THEN
                    REVOKE SELECT (id, photo_storage_path), UPDATE (photo_storage_path)
                        ON enrollment_submissions FROM k2_worker;
                    REVOKE INSERT ON audit_events FROM k2_worker;
                END IF;
            END $$;
        """)
    with op.batch_alter_table("biometric_deletion_records") as batch:
        # Older schema cannot represent raw-frame intents. The NOT NULL
        # constraint deliberately prevents a lossy rollback when they exist.
        batch.alter_column("student_id", existing_type=sa.String(36), nullable=False)
        batch.alter_column("storage_path", existing_type=sa.String(512), type_=sa.String(500))
        batch.drop_constraint("ck_del_student_or_frame", type_="check")
        batch.drop_column("claim_token")
