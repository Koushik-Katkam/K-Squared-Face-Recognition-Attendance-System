"""Harden Supabase RLS, InitPlan evaluation, policy uniqueness, and deletion index parity."""

from alembic import op
from app.services.schedule_conflicts_v1 import occupancy_conflict_query

revision = "k2v9_supabase_lint_hardening"
down_revision = "k2v9_report_audit"
branch_labels = None
depends_on = None

# InitPlan-wrapped SQL expressions so PostgreSQL evaluates session GUCs / current_user once per statement
U = "(SELECT current_user)"
ROLE = "(SELECT current_setting('app.current_role', true))"
UID = "nullif((SELECT current_setting('app.current_user_id', true)), '')"
UID_RAW = "(SELECT current_setting('app.current_user_id', true))"
DEPT = "nullif((SELECT current_setting('app.current_department_id', true)), '')"
DEPT_RAW = "(SELECT current_setting('app.current_department_id', true))"
BYPASS = "(SELECT current_setting('app.bypass_rls', true)) = 'on'"
GRANT_DIGEST = "nullif((SELECT current_setting('app.account_grant_digest', true)), '')"
LOGIN_EMAIL = "nullif((SELECT current_setting('app.login_email', true)), '')"
LOGIN_FB = "nullif((SELECT current_setting('app.login_firebase_uid', true)), '')"

INSTITUTIONAL_ACTOR = f"({U} <> 'k2_app' OR {ROLE} IS DISTINCT FROM 'DEVELOPER')"

ALL_RLS_TABLES = (
    "academic_years",
    "account_grants",
    "ai_agent_evaluation_benchmarks",
    "alembic_version",
    "attendance_appeals",
    "attendance_records",
    "attendance_sessions",
    "attendance_units",
    "audit_events",
    "auth_sessions",
    "authorized_class_groups",
    "biometric_consent_revisions",
    "biometric_deletion_records",
    "capture_batches",
    "class_group_member_cohorts",
    "cohorts",
    "commit_receipts",
    "departments",
    "enrollment_profiles",
    "enrollment_submissions",
    "enrollments",
    "face_evidences",
    "faculty",
    "faculty_assignments",
    "faculty_substitutions",
    "frames",
    "mfa_credentials",
    "model_artifacts",
    "outbox_events",
    "policy_versions",
    "roster_snapshots",
    "snapshot_student_items",
    "stream_tickets",
    "student_data_corrections",
    "students",
    "subject_offerings",
    "subjects",
    "terms",
    "timetable_exceptions",
    "timetable_slots",
    "users",
    "vision_jobs",
    "worker_heartbeats",
)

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

CATALOG_TABLES = (
    "departments", "cohorts", "academic_years", "terms", "subjects", "subject_offerings",
)

SCHEDULE_TABLES = ("faculty_substitutions", "timetable_slots", "timetable_exceptions")


def _drop_policy(table: str, name: str) -> None:
    op.execute(f"DROP POLICY IF EXISTS {name} ON public.{table}")


def _if_role(role_name: str, statements: list[str]) -> None:
    joined = "\n        ".join(stmt.rstrip(";") + ";" for stmt in statements)
    op.execute(f"""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role_name}') THEN
            {joined}
        END IF;
    END $$""")


def upgrade() -> None:
    # 1. Remove redundant duplicate index on biometric_deletion_records (keep ix_biometric_deletion_records_student_id)
    op.drop_index("idx_biometric_del_student", table_name="biometric_deletion_records", if_exists=True)

    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    # 2. Ensure schema parity objects exist cleanly on databases synced from earlier snapshots
    op.execute("""
        DO $$ BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM information_schema.table_constraints
                WHERE table_schema = 'public' AND table_name = 'account_grants'
                  AND constraint_name = 'ck_account_grant_purpose'
            ) THEN
                ALTER TABLE public.account_grants
                ADD CONSTRAINT ck_account_grant_purpose CHECK (purpose IN ('SETUP', 'RECOVERY'));
            END IF;
        END $$
    """)

    op.execute(f"""
        CREATE OR REPLACE FUNCTION public.k2_check_schedule_occupancy() RETURNS trigger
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
    for table in SCHEDULE_TABLES:
        op.execute(f"""
            DO $$ BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_trigger t
                    JOIN pg_class c ON c.oid = t.tgrelid
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = 'public' AND c.relname = '{table}'
                      AND t.tgname = 'k2_check_schedule_occupancy'
                ) THEN
                    CREATE TRIGGER k2_check_schedule_occupancy
                    AFTER INSERT OR UPDATE ON public.{table}
                    FOR EACH ROW EXECUTE FUNCTION public.k2_check_schedule_occupancy();
                END IF;
            END $$
        """)

    # 3. Enable + Force RLS on every table in public and remove redundant service_role/anon/authenticated overlap policies
    for table in ALL_RLS_TABLES:
        op.execute(f"ALTER TABLE IF EXISTS public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE IF EXISTS public.{table} FORCE ROW LEVEL SECURITY")
        _drop_policy(table, "service_role_all")
        _drop_policy(table, "anon_select")
        _drop_policy(table, "authenticated_select")

    # 4. Refresh institutional_actor_only restrictive policies with InitPlan wrapping
    for table in INSTITUTIONAL_TABLES:
        _drop_policy(table, "institutional_actor_only")
        op.execute(f"""
            CREATE POLICY institutional_actor_only ON public.{table} AS RESTRICTIVE FOR ALL
            USING ({INSTITUTIONAL_ACTOR}) WITH CHECK ({INSTITUTIONAL_ACTOR})
        """)

    # 5. Catalog tables: single InitPlan-wrapped SELECT policy per table
    for table in CATALOG_TABLES:
        _drop_policy(table, "k2_catalog_authenticated_select")
        op.execute(f"""
            CREATE POLICY k2_catalog_authenticated_select ON public.{table}
            FOR SELECT TO PUBLIC USING (
                {BYPASS}
                OR ({ROLE} IS NOT NULL AND {ROLE} <> '')
                OR ({DEPT_RAW} IS NOT NULL AND {DEPT_RAW} <> '')
            )
        """)

    # 6. attendance_sessions: single consolidated FOR ALL TO PUBLIC policy (department isolation + worker)
    _drop_policy("attendance_sessions", "k2_dept_isolation_sessions")
    _drop_policy("attendance_sessions", "k2_worker_sessions_all")
    _drop_policy("attendance_sessions", "k2_attendance_sessions_access")
    sess_cond = f"""(
        {U} = 'k2_worker'
        OR {ROLE} IN ('DEVELOPER', 'SUPER_ADMIN', 'WORKER')
        OR {BYPASS}
        OR (
            {DEPT_RAW} IS NOT NULL AND {DEPT_RAW} <> ''
            AND EXISTS (
                SELECT 1 FROM public.subject_offerings so
                JOIN public.subjects subj ON subj.id = so.subject_id
                WHERE so.id = attendance_sessions.offering_id
                  AND subj.department_id = {DEPT_RAW}
            )
        )
    )"""
    op.execute(f"""
        CREATE POLICY k2_attendance_sessions_access ON public.attendance_sessions
        FOR ALL TO PUBLIC USING ({sess_cond}) WITH CHECK ({sess_cond})
    """)

    # 7. users: consolidate SELECT policies + wrap INSERT/UPDATE/RESTRICTIVE
    for pol in ("k2_app_users_select", "k2_account_read", "k2_worker_sysadmin_select", "k2_users_select"):
        _drop_policy("users", pol)
    _drop_policy("users", "k2_account_update")
    _drop_policy("users", "invited_accounts_insert")
    _drop_policy("users", "operator_own_account")

    account_scope = f"""(
        id = {UID}
        OR {ROLE} = 'SUPER_ADMIN'
        OR ({ROLE} = 'ADMIN' AND department_id = {DEPT} AND role NOT IN ('SUPER_ADMIN', 'DEVELOPER'))
    )"""
    op.execute(f"""
        CREATE POLICY k2_users_select ON public.users FOR SELECT TO PUBLIC USING (
            (
                {U} = 'k2_app' AND (
                    {account_scope}
                    OR email = {LOGIN_EMAIL}
                    OR firebase_uid = {LOGIN_FB}
                )
            ) OR (
                ({U} = 'k2_worker' OR {ROLE} = 'WORKER')
                AND role IN ('SUPER_ADMIN', 'DEVELOPER')
            )
        )
    """)
    op.execute(f"""
        CREATE POLICY k2_account_update ON public.users FOR UPDATE TO PUBLIC
        USING ({U} = 'k2_app' AND {account_scope})
        WITH CHECK ({U} = 'k2_app' AND {account_scope})
    """)
    op.execute(f"""
        CREATE POLICY invited_accounts_insert ON public.users FOR INSERT TO PUBLIC WITH CHECK (
            {U} = 'k2_app' AND role IN ('FACULTY', 'SUB_ADMIN', 'STUDENT', 'ADMIN')
            AND NOT is_active AND (
                {ROLE} = 'SUPER_ADMIN'
                OR ({ROLE} = 'ADMIN' AND role <> 'ADMIN' AND department_id = {DEPT})
            )
        )
    """)
    op.execute(f"""
        CREATE POLICY operator_own_account ON public.users AS RESTRICTIVE FOR ALL TO PUBLIC
        USING ({INSTITUTIONAL_ACTOR} OR id = {UID_RAW})
        WITH CHECK ({INSTITUTIONAL_ACTOR} OR id = {UID_RAW})
    """)

    # 8. worker_heartbeats: split ALL vs readiness SELECT so no SELECT overlap occurs
    for pol in (
        "k2_worker_heartbeats_all", "k2_app_readiness_workers",
        "k2_worker_heartbeats_select", "k2_worker_heartbeats_insert",
        "k2_worker_heartbeats_update", "k2_worker_heartbeats_delete",
    ):
        _drop_policy("worker_heartbeats", pol)
    worker_pred = f"({U} = 'k2_worker' OR {ROLE} = 'WORKER')"
    op.execute(f"""
        CREATE POLICY k2_worker_heartbeats_select ON public.worker_heartbeats
        FOR SELECT TO PUBLIC USING ({U} = 'k2_app' OR {worker_pred})
    """)
    op.execute(f"""
        CREATE POLICY k2_worker_heartbeats_insert ON public.worker_heartbeats
        FOR INSERT TO PUBLIC WITH CHECK ({worker_pred})
    """)
    op.execute(f"""
        CREATE POLICY k2_worker_heartbeats_update ON public.worker_heartbeats
        FOR UPDATE TO PUBLIC USING ({worker_pred}) WITH CHECK ({worker_pred})
    """)
    op.execute(f"""
        CREATE POLICY k2_worker_heartbeats_delete ON public.worker_heartbeats
        FOR DELETE TO PUBLIC USING ({worker_pred})
    """)

    # 9. Other worker tables (`vision_jobs`, `frames`, `capture_batches`, `face_evidences`, `enrollment_profiles`, `roster_snapshots`, `snapshot_student_items`)
    worker_all = (
        ("vision_jobs", "k2_worker_jobs_all"),
        ("frames", "k2_worker_frames_all"),
        ("face_evidences", "k2_worker_evidences_all"),
    )
    for table, pol in worker_all:
        _drop_policy(table, pol)
        op.execute(f"""
            CREATE POLICY {pol} ON public.{table} FOR ALL TO PUBLIC
            USING ({worker_pred}) WITH CHECK ({worker_pred})
        """)
    worker_sel = (
        ("capture_batches", "k2_worker_batches_select"),
        ("enrollment_profiles", "k2_worker_profiles_select"),
        ("roster_snapshots", "k2_worker_roster_select"),
        ("snapshot_student_items", "k2_worker_items_select"),
    )
    for table, pol in worker_sel:
        _drop_policy(table, pol)
        op.execute(f"""
            CREATE POLICY {pol} ON public.{table} FOR SELECT TO PUBLIC USING ({worker_pred})
        """)

    # 10. Timetable / schedule tables: non-overlapping per-command policies
    faculty_id = f"(SELECT f.id FROM public.faculty f WHERE f.user_id = {UID})"
    teacher = f"{ROLE} IN ('FACULTY', 'SUB_ADMIN')"
    campus_admin = f"{ROLE} IN ('SUPER_ADMIN', 'DEVELOPER')"

    _drop_policy("faculty", "k2_schedule_faculty_lookup")
    _drop_policy("faculty", "invited_faculty_insert")
    op.execute(f"""
        CREATE POLICY k2_schedule_faculty_lookup ON public.faculty FOR SELECT TO PUBLIC USING (
            ({teacher} AND user_id = {UID})
            OR ({ROLE} = 'ADMIN' AND department_id = {DEPT})
            OR {campus_admin}
        )
    """)
    op.execute(f"""
        CREATE POLICY invited_faculty_insert ON public.faculty FOR INSERT TO PUBLIC WITH CHECK (
            {U} = 'k2_app'
            AND ({ROLE} = 'SUPER_ADMIN' OR ({ROLE} = 'ADMIN' AND department_id = {DEPT}))
            AND EXISTS (
                SELECT 1 FROM public.users account WHERE account.id = faculty.user_id
                  AND account.department_id = faculty.department_id AND NOT account.is_active
                  AND account.role IN ('FACULTY', 'SUB_ADMIN')
            )
        )
    """)

    _drop_policy("faculty_assignments", "k2_schedule_own_assignments")
    op.execute(f"""
        CREATE POLICY k2_schedule_own_assignments ON public.faculty_assignments FOR SELECT TO PUBLIC
        USING ({teacher} AND faculty_id = {faculty_id})
    """)

    reads = {
        "faculty_substitutions": f"{faculty_id} IN (original_faculty_id, substitute_faculty_id)",
        "timetable_slots": f"""faculty_id = {faculty_id} OR EXISTS (
            SELECT 1 FROM public.faculty_substitutions s
            WHERE s.slot_id = timetable_slots.id AND s.offering_id = timetable_slots.offering_id
              AND s.substitute_faculty_id = {faculty_id} AND s.status = 'APPROVED'
        )""",
        "timetable_exceptions": f"""EXISTS (
            SELECT 1 FROM public.timetable_slots t
            WHERE t.offering_id = timetable_exceptions.offering_id AND t.faculty_id = {faculty_id}
              AND (timetable_exceptions.slot_id IS NULL OR timetable_exceptions.slot_id = t.id)
        ) OR EXISTS (
            SELECT 1 FROM public.faculty_assignments a
            WHERE a.offering_id = timetable_exceptions.offering_id AND a.faculty_id = {faculty_id}
              AND a.is_active AND timetable_exceptions.exception_date BETWEEN a.start_date AND a.end_date
              AND timetable_exceptions.slot_id IS NULL
        ) OR EXISTS (
            SELECT 1 FROM public.faculty_substitutions s
            WHERE s.offering_id = timetable_exceptions.offering_id AND s.substitute_faculty_id = {faculty_id}
              AND s.status = 'APPROVED' AND s.substitution_date = timetable_exceptions.exception_date
              AND (timetable_exceptions.slot_id IS NULL OR timetable_exceptions.slot_id = s.slot_id)
        )""",
    }
    for table in SCHEDULE_TABLES:
        for pol in (
            "k2_schedule_access_policy", "k2_schedule_manage", "k2_schedule_teach",
            "k2_schedule_select", "k2_schedule_insert", "k2_schedule_update", "k2_schedule_delete",
        ):
            _drop_policy(table, pol)
        manage = f"""{campus_admin} OR ({ROLE} = 'ADMIN' AND EXISTS (
            SELECT 1 FROM public.subject_offerings o JOIN public.subjects s ON s.id = o.subject_id
            WHERE o.id = {table}.offering_id AND s.department_id = {DEPT}
        ))"""
        op.execute(f"""
            CREATE POLICY k2_schedule_select ON public.{table} FOR SELECT TO PUBLIC
            USING (({manage}) OR ({teacher} AND ({reads[table]})))
        """)
        op.execute(f"""
            CREATE POLICY k2_schedule_insert ON public.{table} FOR INSERT TO PUBLIC
            WITH CHECK ({manage})
        """)
        op.execute(f"""
            CREATE POLICY k2_schedule_update ON public.{table} FOR UPDATE TO PUBLIC
            USING ({manage}) WITH CHECK ({manage})
        """)
        op.execute(f"""
            CREATE POLICY k2_schedule_delete ON public.{table} FOR DELETE TO PUBLIC
            USING ({manage})
        """)

    # 11. Auth & session tables (`account_grants`, `auth_sessions`, `mfa_credentials`, `stream_tickets`)
    _drop_policy("account_grants", "account_grants_read")
    _drop_policy("account_grants", "account_grants_issue")
    _drop_policy("account_grants", "account_grants_consume")
    grant_manage = f"""(
        {ROLE} = 'SUPER_ADMIN'
        OR ({ROLE} = 'ADMIN' AND EXISTS (
            SELECT 1 FROM public.users account
            WHERE account.id = account_grants.user_id AND account.department_id = {DEPT}
              AND account.role NOT IN ('ADMIN', 'DEVELOPER', 'SUPER_ADMIN')
        ))
    )"""
    op.execute(f"""
        CREATE POLICY account_grants_read ON public.account_grants FOR SELECT TO PUBLIC
        USING ({U} = 'k2_app' AND (digest = {GRANT_DIGEST} OR ({grant_manage} AND issued_by = {UID})))
    """)
    op.execute(f"""
        CREATE POLICY account_grants_issue ON public.account_grants FOR INSERT TO PUBLIC
        WITH CHECK ({U} = 'k2_app' AND {grant_manage} AND issued_by = {UID})
    """)
    op.execute(f"""
        CREATE POLICY account_grants_consume ON public.account_grants FOR UPDATE TO PUBLIC
        USING ({U} = 'k2_app' AND digest = {GRANT_DIGEST} AND consumed_at IS NULL)
        WITH CHECK ({U} = 'k2_app' AND digest = {GRANT_DIGEST} AND consumed_at IS NOT NULL)
    """)

    _drop_policy("auth_sessions", "auth_sessions_read")
    _drop_policy("auth_sessions", "auth_sessions_create")
    _drop_policy("auth_sessions", "auth_sessions_update")
    sess_scope = f"""(
        user_id = {UID}
        OR {ROLE} = 'SUPER_ADMIN'
        OR ({ROLE} = 'ADMIN' AND EXISTS (
            SELECT 1 FROM public.users account
            WHERE account.id = auth_sessions.user_id AND account.department_id = {DEPT}
              AND account.role NOT IN ('DEVELOPER', 'SUPER_ADMIN')
        ))
    )"""
    op.execute(f"""
        CREATE POLICY auth_sessions_read ON public.auth_sessions FOR SELECT TO PUBLIC
        USING ({U} = 'k2_app' AND {sess_scope})
    """)
    op.execute(f"""
        CREATE POLICY auth_sessions_create ON public.auth_sessions FOR INSERT TO PUBLIC
        WITH CHECK ({U} = 'k2_app' AND user_id = {UID})
    """)
    op.execute(f"""
        CREATE POLICY auth_sessions_update ON public.auth_sessions FOR UPDATE TO PUBLIC
        USING ({U} = 'k2_app' AND {sess_scope}) WITH CHECK ({U} = 'k2_app' AND {sess_scope})
    """)

    _drop_policy("mfa_credentials", "mfa_credentials_owner")
    mfa_bind = f"({U} = 'k2_app' AND user_id = {UID_RAW})"
    op.execute(f"""
        CREATE POLICY mfa_credentials_owner ON public.mfa_credentials FOR ALL TO PUBLIC
        USING ({mfa_bind}) WITH CHECK ({mfa_bind})
    """)

    _drop_policy("stream_tickets", "stream_tickets_own")
    op.execute(f"""
        CREATE POLICY stream_tickets_own ON public.stream_tickets FOR ALL TO PUBLIC
        USING ({mfa_bind}) WITH CHECK ({mfa_bind})
    """)

    # 12. audit_events: consolidate TO PUBLIC inserts + wrap restrictive policies
    for pol in (
        "k2_account_audit", "auth_session_audit", "mfa_account_audit",
        "attendance_report_audit_insert", "k2_audit_events_app_insert",
        "institutional_audit_read", "operator_account_audit",
    ):
        _drop_policy("audit_events", pol)

    op.execute(f"""
        CREATE POLICY k2_audit_events_app_insert ON public.audit_events FOR INSERT TO PUBLIC WITH CHECK (
            {U} = 'k2_app' AND actor_id = {UID} AND (
                action IN (
                    'USER_STATUS_CHANGED', 'USER_SESSION_REVOKED', 'USER_SESSIONS_REVOKED', 'FIREBASE_IDENTITY_LINKED',
                    'ACCOUNT_GRANT_ISSUED', 'ACCOUNT_GRANT_REDEEMED',
                    'MFA_ENROLLED', 'MFA_RECOVERY_USED', 'MFA_RECOVERY_REPLACED', 'USER_PASSWORD_CHANGED'
                )
                OR (
                    action = 'ATTENDANCE_REPORT_EXPORTED'
                    AND session_id IS NULL
                    AND after_state ->> 'format' IN ('CSV', 'XLSX', 'CORRECTIONS_CSV')
                    AND after_state ->> 'sha256' ~ '^[0-9a-f]{{64}}$'
                    AND EXISTS (
                        SELECT 1 FROM public.subject_offerings offering
                        JOIN public.subjects subject ON subject.id = offering.subject_id
                        WHERE offering.id = after_state ->> 'offering_id' AND (
                            {ROLE} = 'SUPER_ADMIN'
                            OR ({ROLE} IN ('ADMIN', 'SUB_ADMIN') AND subject.department_id = {DEPT_RAW})
                            OR (
                                {ROLE} = 'FACULTY' AND EXISTS (
                                    SELECT 1 FROM public.faculty_assignments assignment
                                    JOIN public.faculty teacher ON teacher.id = assignment.faculty_id
                                    WHERE assignment.offering_id = offering.id AND assignment.is_active
                                      AND teacher.user_id = actor_id
                                      AND assignment.start_date <= CURRENT_DATE
                                      AND (assignment.end_date IS NULL OR assignment.end_date >= CURRENT_DATE)
                                )
                            )
                        )
                    )
                )
            )
        )
    """)
    op.execute(f"""
        CREATE POLICY institutional_audit_read ON public.audit_events AS RESTRICTIVE FOR SELECT TO PUBLIC
        USING ({INSTITUTIONAL_ACTOR})
    """)
    op.execute(f"""
        CREATE POLICY operator_account_audit ON public.audit_events AS RESTRICTIVE FOR INSERT TO PUBLIC
        WITH CHECK ({INSTITUTIONAL_ACTOR} OR (
            actor_id = {UID_RAW} AND action IN (
                'MFA_ENROLLED', 'MFA_RECOVERY_USED', 'MFA_RECOVERY_REPLACED', 'USER_PASSWORD_CHANGED',
                'USER_SESSION_REVOKED', 'FIREBASE_IDENTITY_LINKED'
            )
        ))
    """)

    # 13. model_artifacts, outbox_events, biometric_deletion_records, students, enrollment_submissions
    _drop_policy("model_artifacts", "k2_app_readiness_models")
    op.execute(f"""
        CREATE POLICY k2_app_readiness_models ON public.model_artifacts FOR SELECT TO PUBLIC
        USING ({U} = 'k2_app' AND approval_status = 'APPROVED')
    """)

    _drop_policy("outbox_events", "outbox_read")
    _drop_policy("outbox_events", "outbox_write")
    _drop_policy("outbox_events", "outbox_dispatch")
    outbox_app = f"{U} = 'k2_app'"
    outbox_staff = f"{ROLE} IN ('FACULTY','SUB_ADMIN','ADMIN')"
    outbox_relay = f"{outbox_app} AND {ROLE} = 'OUTBOX_RELAY'"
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
    outbox_visible = f"({ROLE} = 'SUPER_ADMIN' OR {outbox_own} OR ({outbox_staff} AND ({outbox_dept} OR {outbox_sess})))"
    outbox_writable = f"""({outbox_visible}
        OR ({ROLE} = 'STUDENT' AND {outbox_dept} AND event_type IN ('ATTENDANCE_APPEALED','CORRECTION_SUBMITTED'))
        OR ({outbox_staff} AND channel = 'global:admin' AND event_type IN ('ENROLLMENT_SUBMITTED','ENROLLMENT_DECIDED'))
        OR ({ROLE} IN ('ADMIN','SUB_ADMIN','FACULTY') AND event_type IN ('ATTENDANCE_APPEAL_REVIEWED','CORRECTION_REVIEWED')
            AND EXISTS (SELECT 1 FROM public.students s JOIN public.cohorts c ON c.id = s.cohort_id
                        WHERE channel = 'user:' || s.id AND c.department_id = {DEPT_RAW}))
    )"""
    op.execute(f"CREATE POLICY outbox_read ON public.outbox_events FOR SELECT TO PUBLIC USING ({outbox_relay} OR ({outbox_app} AND {outbox_visible}))")
    op.execute(f"CREATE POLICY outbox_write ON public.outbox_events FOR INSERT TO PUBLIC WITH CHECK ({outbox_app} AND NOT is_published AND published_at IS NULL AND {outbox_writable})")
    op.execute(f"CREATE POLICY outbox_dispatch ON public.outbox_events FOR UPDATE TO PUBLIC USING ({outbox_relay}) WITH CHECK ({outbox_relay})")
    _if_role("k2_app", [
        "ALTER POLICY outbox_read ON public.outbox_events TO k2_app",
        "ALTER POLICY outbox_write ON public.outbox_events TO k2_app",
        "ALTER POLICY outbox_dispatch ON public.outbox_events TO k2_app",
    ])
    _drop_policy("outbox_events", "worker_frame_event")
    _if_role("k2_worker", [f"""
        CREATE POLICY worker_frame_event ON public.outbox_events FOR INSERT TO k2_worker WITH CHECK (
            {ROLE} = 'WORKER'
            AND NOT is_published AND published_at IS NULL AND event_type IN ('FRAME_PROCESSED','PROPOSAL_READY')
            AND EXISTS (SELECT 1 FROM public.vision_jobs j WHERE j.worker_id = {UID_RAW}
                        AND j.status IN ('RUNNING','LEASED') AND j.lease_expires_at > clock_timestamp()
                        AND channel = 'session:' || j.session_id AND payload->>'frame_id' = j.frame_id)
        )
    """])
    _drop_policy("outbox_events", "k2_self_submit_event")
    _if_role("k2_app", [f"""
        CREATE POLICY k2_self_submit_event ON public.outbox_events FOR INSERT TO k2_app WITH CHECK (
            {ROLE} = 'STUDENT' AND channel = 'global:admin'
            AND event_type = 'ENROLLMENT_SUBMITTED' AND NOT is_published
            AND payload::jsonb = jsonb_build_object('submission_id', payload ->> 'submission_id')
            AND EXISTS (SELECT 1 FROM public.enrollment_submissions s WHERE s.id = payload ->> 'submission_id'
                        AND s.status = 'PENDING_REVIEW')
        )
    """])

    # 14. biometric_deletion_records (split ALL vs INSERT so student portrait deletion never overlaps ADMIN ALL)
    for pol in (
        "k2_admin_biometric_del_policy", "k2_student_request_portrait_deletion",
        "k2_biometric_del_select", "k2_biometric_del_insert",
        "k2_biometric_del_update", "k2_biometric_del_delete",
    ):
        _drop_policy("biometric_deletion_records", pol)

    del_cond = f"""(
        {BYPASS}
        OR {U} = 'k2_worker'
        OR {ROLE} IN ('DEVELOPER', 'SUPER_ADMIN', 'WORKER')
        OR (
            {ROLE} IN ('ADMIN', 'SUB_ADMIN')
            AND EXISTS (
                SELECT 1 FROM public.students s
                JOIN public.cohorts c ON c.id = s.cohort_id
                WHERE s.id = biometric_deletion_records.student_id
                  AND c.department_id = {DEPT_RAW}
            )
        )
    )"""
    student_del_req = f"""(
        {ROLE} = 'STUDENT'
        AND target_type = 'ENROLLMENT_PORTRAIT' AND status = 'PENDING'
        AND requested_by_user_id = {UID_RAW}
        AND EXISTS (
            SELECT 1 FROM public.users u JOIN public.students s ON s.id = u.student_id
            JOIN public.enrollment_submissions e ON e.roll_number = s.roll_number
            WHERE u.id = requested_by_user_id AND s.id = biometric_deletion_records.student_id
              AND e.id = target_id AND e.photo_storage_path = storage_path
        )
    )"""
    op.execute(f"CREATE POLICY k2_biometric_del_select ON public.biometric_deletion_records FOR SELECT TO PUBLIC USING ({del_cond})")
    op.execute(f"CREATE POLICY k2_biometric_del_insert ON public.biometric_deletion_records FOR INSERT TO PUBLIC WITH CHECK ({del_cond} OR {student_del_req})")
    op.execute(f"CREATE POLICY k2_biometric_del_update ON public.biometric_deletion_records FOR UPDATE TO PUBLIC USING ({del_cond}) WITH CHECK ({del_cond})")
    op.execute(f"CREATE POLICY k2_biometric_del_delete ON public.biometric_deletion_records FOR DELETE TO PUBLIC USING ({del_cond})")
    _if_role("k2_app", [
        "ALTER POLICY k2_biometric_del_select ON public.biometric_deletion_records TO k2_app",
        "ALTER POLICY k2_biometric_del_insert ON public.biometric_deletion_records TO k2_app",
        "ALTER POLICY k2_biometric_del_update ON public.biometric_deletion_records TO k2_app",
        "ALTER POLICY k2_biometric_del_delete ON public.biometric_deletion_records TO k2_app",
    ])

    # 15. students & enrollment_submissions withdraw/self policies (InitPlan-wrapped)
    own_id = f"(SELECT u.student_id FROM public.users u WHERE u.id = {UID_RAW} AND u.role = 'STUDENT')"
    self_student = f"({ROLE} = 'STUDENT' AND id = {own_id})"
    privileged = f"{ROLE} IN ('DEVELOPER', 'SUPER_ADMIN')"
    _drop_policy("students", "k2_withdraw_student_read")
    _drop_policy("students", "k2_withdraw_student_lock")
    _drop_policy("students", "k2_unused_student_delete")
    op.execute(f"CREATE POLICY k2_withdraw_student_read ON public.students FOR SELECT TO PUBLIC USING ({self_student} OR {privileged})")
    op.execute(f"CREATE POLICY k2_withdraw_student_lock ON public.students FOR UPDATE TO PUBLIC USING ({self_student} OR {privileged}) WITH CHECK (false)")
    op.execute(f"CREATE POLICY k2_unused_student_delete ON public.students FOR DELETE TO PUBLIC USING ({privileged})")

    own_submission = f"""({ROLE} = 'STUDENT' AND EXISTS (
        SELECT 1 FROM public.students s WHERE s.id = {own_id} AND s.roll_number = enrollment_submissions.roll_number
    ))"""
    _drop_policy("enrollment_submissions", "k2_withdraw_submission_read")
    _drop_policy("enrollment_submissions", "k2_withdraw_submission")
    op.execute(f"""
        CREATE POLICY k2_withdraw_submission_read ON public.enrollment_submissions FOR SELECT TO PUBLIC
        USING ({own_submission} OR {privileged})
    """)
    op.execute(f"""
        CREATE POLICY k2_withdraw_submission ON public.enrollment_submissions FOR UPDATE TO PUBLIC
        USING ({own_submission}) WITH CHECK (
            {own_submission} AND status = 'WITHDRAWN' AND NOT consent_acknowledged
            AND (left(photo_storage_path, 15) = '[PENDING_PURGE_' OR left(photo_storage_path, 17) = '[CONFIRMED_PURGED')
        )
    """)
    _if_role("k2_app", [
        "ALTER POLICY k2_withdraw_submission_read ON public.enrollment_submissions TO k2_app",
        "ALTER POLICY k2_withdraw_submission ON public.enrollment_submissions TO k2_app",
    ])

    # 16. Role-scoped k2_app policies on consent, faculty ledger, and self-service tables when k2_app exists
    own_profile = f"({ROLE} = 'STUDENT' AND student_id = {own_id})"
    _drop_policy("enrollment_profiles", "k2_withdraw_profile_read")
    _drop_policy("enrollment_profiles", "k2_withdraw_profile_wipe")
    _if_role("k2_app", [
        f"CREATE POLICY k2_withdraw_profile_read ON public.enrollment_profiles FOR SELECT TO k2_app USING ({own_profile})",
        f"""CREATE POLICY k2_withdraw_profile_wipe ON public.enrollment_profiles FOR UPDATE TO k2_app
            USING ({own_profile}) WITH CHECK ({own_profile} AND NOT is_active AND vector_data::jsonb = '[]'::jsonb)""",
    ])

    teacher_assign = f"""EXISTS (
        SELECT 1 FROM public.faculty_assignments fa JOIN public.faculty f ON f.id = fa.faculty_id
        WHERE fa.offering_id = enrollments.offering_id AND fa.is_active AND f.user_id = {UID}
          AND fa.start_date <= CURRENT_DATE AND (fa.end_date IS NULL OR fa.end_date >= CURRENT_DATE)
    )"""
    teacher_assign_e = teacher_assign.replace("enrollments.offering_id", "e.offering_id")
    self_c = f"({ROLE} = 'STUDENT' AND student_id = (SELECT u.student_id FROM public.users u WHERE u.id = {UID} AND u.role = 'STUDENT'))"
    admin_c = f"""({ROLE} = 'ADMIN' AND EXISTS (
        SELECT 1 FROM public.students s JOIN public.cohorts c ON c.id = s.cohort_id
        WHERE s.id = biometric_consent_revisions.student_id AND c.department_id = {DEPT}
    ))"""
    faculty_c = f"""({teacher} AND EXISTS (
        SELECT 1 FROM public.enrollments e WHERE e.student_id = biometric_consent_revisions.student_id
          AND e.status = 'ACTIVE' AND e.effective_start <= CURRENT_DATE
          AND (e.effective_end IS NULL OR e.effective_end >= CURRENT_DATE) AND {teacher_assign_e}
    ))"""
    teaches = f"({teacher} AND {teacher_assign})"
    admin_off = f"""({ROLE} = 'SUPER_ADMIN' OR ({ROLE} = 'ADMIN' AND EXISTS (
        SELECT 1 FROM public.subject_offerings o JOIN public.subjects sub ON sub.id = o.subject_id
        WHERE o.id = enrollments.offering_id AND sub.department_id = {DEPT_RAW}
    )))"""
    enrolled_stu = faculty_c.replace("biometric_consent_revisions.student_id", "students.id")
    own_dept_stu = f"({ROLE} IN ('ADMIN','SUB_ADMIN') AND EXISTS (SELECT 1 FROM public.cohorts c WHERE c.id = students.cohort_id AND c.department_id = {DEPT_RAW}))"
    export_allowed = f"({admin_off} OR {teaches})".replace("enrollments.offering_id", "(audit_events.before_state ->> 'offering_id')")
    can_read_c = f"({ROLE} = 'SUPER_ADMIN' OR {self_c} OR {admin_c} OR {faculty_c})"
    can_append_c = f"(({ROLE} = 'SUPER_ADMIN' OR {self_c} OR ({ROLE} = 'ADMIN' AND {admin_c})) AND recorded_by = {UID_RAW})"

    for tbl, pol in (
        ("biometric_consent_revisions", "consent_read"),
        ("biometric_consent_revisions", "consent_append"),
        ("enrollments", "consent_enrolled_lookup"),
        ("students", "consent_offering_students"),
        ("students", "consent_dept_student"),
        ("students", "consent_dept_lock"),
        ("model_artifacts", "consent_model_read"),
        ("enrollment_profiles", "consent_pack_profiles"),
        ("audit_events", "consent_pack_audit"),
    ):
        _drop_policy(tbl, pol)

    _if_role("k2_app", [
        f"CREATE POLICY consent_read ON public.biometric_consent_revisions FOR SELECT TO k2_app USING ({can_read_c})",
        f"CREATE POLICY consent_append ON public.biometric_consent_revisions FOR INSERT TO k2_app WITH CHECK ({can_append_c})",
        f"""CREATE POLICY consent_enrolled_lookup ON public.enrollments FOR SELECT TO k2_app USING (
            ({teaches} OR {admin_off}) AND status = 'ACTIVE' AND effective_start <= CURRENT_DATE
            AND (effective_end IS NULL OR effective_end >= CURRENT_DATE)
        )""",
        f"CREATE POLICY consent_offering_students ON public.students FOR SELECT TO k2_app USING ({enrolled_stu})",
        f"CREATE POLICY consent_dept_student ON public.students FOR SELECT TO k2_app USING ({own_dept_stu})",
        f"CREATE POLICY consent_dept_lock ON public.students FOR UPDATE TO k2_app USING ({ROLE} = 'ADMIN' AND {own_dept_stu}) WITH CHECK (false)",
        f"CREATE POLICY consent_model_read ON public.model_artifacts FOR SELECT TO k2_app USING ({ROLE} IN ('FACULTY','SUB_ADMIN','ADMIN','SUPER_ADMIN') AND task = 'RECOGNITION' AND approval_status = 'APPROVED')",
        f"""CREATE POLICY consent_pack_profiles ON public.enrollment_profiles FOR SELECT TO k2_app USING (
            is_active AND provenance_verified AND EXISTS (
                SELECT 1 FROM public.biometric_consent_revisions c
                WHERE c.student_id = enrollment_profiles.student_id AND c.granted
                  AND c.purpose = 'CLASSROOM_ATTENDANCE_RECOGNITION' AND c.notice_version = 'DPDP_ACT_2023_V1'
                  AND c.revision = (SELECT max(latest.revision) FROM public.biometric_consent_revisions latest WHERE latest.student_id = c.student_id)
            ) AND {ROLE} IN ('FACULTY','SUB_ADMIN','ADMIN','SUPER_ADMIN')
        )""",
        f"CREATE POLICY consent_pack_audit ON public.audit_events FOR INSERT TO k2_app WITH CHECK (session_id IS NULL AND action = 'CLASS_PACK_EXPORTED' AND actor_id = {UID_RAW} AND {export_allowed})",
    ])

    own_sub = f"""{ROLE} = 'STUDENT' AND EXISTS (
        SELECT 1 FROM public.students s JOIN public.users u ON u.student_id = s.id
        WHERE u.id = {UID_RAW} AND s.roll_number = enrollment_submissions.roll_number
          AND s.cohort_id = enrollment_submissions.cohort_id AND s.is_active
    )"""
    granted_sub = f"""EXISTS (
        SELECT 1 FROM public.biometric_consent_revisions r JOIN public.students s ON s.id = r.student_id
        WHERE s.roll_number = enrollment_submissions.roll_number AND r.revision = consent_revision
          AND r.granted AND r.recorded_by = {UID_RAW}
    )"""
    pending_sub = f"({own_sub}) AND ({granted_sub}) AND status = 'PENDING_REVIEW' AND consent_acknowledged"
    _drop_policy("enrollment_submissions", "k2_self_submit")
    _drop_policy("enrollment_submissions", "k2_self_resubmit")
    _if_role("k2_app", [
        f"CREATE POLICY k2_self_submit ON public.enrollment_submissions FOR INSERT TO k2_app WITH CHECK ({pending_sub})",
        f"CREATE POLICY k2_self_resubmit ON public.enrollment_submissions FOR UPDATE TO k2_app USING (({own_sub}) AND status IN ('PENDING_REVIEW','RECAPTURE_REQUIRED')) WITH CHECK ({pending_sub})",
    ])

    def _owns_sess(session_ref: str) -> str:
        return f"""({teacher} AND EXISTS (
            SELECT 1 FROM public.attendance_sessions sess
            JOIN public.faculty f ON f.id = sess.faculty_id
            WHERE sess.id = {session_ref} AND f.user_id = {UID_RAW}
        ))"""

    ledger_stmts: list[str] = []
    for tbl in ("attendance_units", "roster_snapshots", "attendance_records", "commit_receipts"):
        _drop_policy(tbl, "k2_faculty_ledger_read")
        _drop_policy(tbl, "k2_faculty_ledger_insert")
        _drop_policy(tbl, "k2_faculty_ledger_update")
        own = _owns_sess(f"{tbl}.session_id")
        chk = own
        if tbl == "commit_receipts":
            chk += f" AND committed_by_user_id = {UID_RAW}"
        elif tbl == "attendance_records":
            chk += f""" AND finalized_by_user_id = {UID_RAW}
                AND EXISTS (SELECT 1 FROM public.attendance_units unit WHERE unit.id = attendance_records.unit_id AND unit.session_id = attendance_records.session_id)
                AND EXISTS (SELECT 1 FROM public.roster_snapshots r JOIN public.snapshot_student_items i ON i.snapshot_id = r.id WHERE r.session_id = attendance_records.session_id AND i.student_id = attendance_records.student_id)"""
        ledger_stmts.append(f"CREATE POLICY k2_faculty_ledger_read ON public.{tbl} FOR SELECT TO k2_app USING ({own})")
        ledger_stmts.append(f"CREATE POLICY k2_faculty_ledger_insert ON public.{tbl} FOR INSERT TO k2_app WITH CHECK ({chk})")
        if tbl in ("attendance_units", "attendance_records"):
            ledger_stmts.append(f"CREATE POLICY k2_faculty_ledger_update ON public.{tbl} FOR UPDATE TO k2_app USING ({own}) WITH CHECK ({chk})")

    own_snap = f"EXISTS (SELECT 1 FROM public.roster_snapshots r WHERE r.id = snapshot_student_items.snapshot_id AND {_owns_sess('r.session_id')})"
    own_batch = _owns_sess("capture_batches.session_id")
    own_frame = f"EXISTS (SELECT 1 FROM public.capture_batches batch WHERE batch.id = frames.batch_id AND {_owns_sess('batch.session_id')})"
    own_ev = f"EXISTS (SELECT 1 FROM public.frames frame JOIN public.capture_batches batch ON batch.id = frame.batch_id WHERE frame.id = face_evidences.frame_id AND {_owns_sess('batch.session_id')})"
    scoped_job = "EXISTS (SELECT 1 FROM public.frames frame JOIN public.capture_batches batch ON batch.id = frame.batch_id WHERE frame.id = vision_jobs.frame_id AND batch.session_id = vision_jobs.session_id AND frame.status = 'QUEUED')"
    audit_scope = f"{_owns_sess('audit_events.session_id')} AND actor_id = {UID_RAW} AND action IN ('ATTENDANCE_COMMITTED','POST_COMMIT_OVERRIDE','APPEAL_PROCESSED','PROPOSAL_REVIEWED')"

    for tbl, cmd in (
        ("snapshot_student_items", "read"), ("snapshot_student_items", "insert"),
        ("capture_batches", "read"), ("capture_batches", "insert"),
        ("frames", "read"), ("frames", "insert"),
        ("face_evidences", "read"),
        ("vision_jobs", "insert"),
        ("audit_events", "read"), ("audit_events", "insert"),
    ):
        _drop_policy(tbl, f"k2_faculty_ledger_{cmd}")

    ledger_stmts.extend([
        f"CREATE POLICY k2_faculty_ledger_read ON public.snapshot_student_items FOR SELECT TO k2_app USING ({own_snap})",
        f"CREATE POLICY k2_faculty_ledger_insert ON public.snapshot_student_items FOR INSERT TO k2_app WITH CHECK ({own_snap})",
        f"CREATE POLICY k2_faculty_ledger_read ON public.capture_batches FOR SELECT TO k2_app USING ({own_batch})",
        f"CREATE POLICY k2_faculty_ledger_insert ON public.capture_batches FOR INSERT TO k2_app WITH CHECK ({own_batch})",
        f"CREATE POLICY k2_faculty_ledger_read ON public.frames FOR SELECT TO k2_app USING ({own_frame})",
        f"CREATE POLICY k2_faculty_ledger_insert ON public.frames FOR INSERT TO k2_app WITH CHECK ({own_frame} AND status = 'QUEUED')",
        f"CREATE POLICY k2_faculty_ledger_read ON public.face_evidences FOR SELECT TO k2_app USING ({own_ev})",
        f"CREATE POLICY k2_faculty_ledger_insert ON public.vision_jobs FOR INSERT TO k2_app WITH CHECK ({_owns_sess('vision_jobs.session_id')} AND {scoped_job} AND job_type = 'FRAME_DETECTION' AND status = 'PENDING' AND attempt_count = 0 AND worker_id IS NULL AND lease_token IS NULL)",
        f"CREATE POLICY k2_faculty_ledger_read ON public.audit_events FOR SELECT TO k2_app USING ({audit_scope})",
        f"CREATE POLICY k2_faculty_ledger_insert ON public.audit_events FOR INSERT TO k2_app WITH CHECK ({audit_scope})",
    ])
    _if_role("k2_app", ledger_stmts)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for table in ALL_RLS_TABLES:
            _if_role("service_role", [
                f"""
                IF NOT EXISTS (
                    SELECT 1 FROM pg_policies
                    WHERE schemaname = 'public' AND tablename = '{table}' AND policyname = 'service_role_all'
                ) THEN
                    CREATE POLICY service_role_all ON public.{table}
                    FOR ALL TO service_role USING (true) WITH CHECK (true);
                END IF
                """
            ])
        for table in SCHEDULE_TABLES:
            for pol in ("k2_schedule_select", "k2_schedule_insert", "k2_schedule_update", "k2_schedule_delete"):
                _drop_policy(table, pol)
            op.execute(f"CREATE POLICY k2_schedule_manage ON public.{table} FOR ALL USING (false) WITH CHECK (false)")
            op.execute(f"CREATE POLICY k2_schedule_teach ON public.{table} FOR SELECT USING (false)")
        for pol in (
            "k2_biometric_del_select", "k2_biometric_del_insert",
            "k2_biometric_del_update", "k2_biometric_del_delete",
        ):
            _drop_policy("biometric_deletion_records", pol)
        op.execute("CREATE POLICY k2_admin_biometric_del_policy ON public.biometric_deletion_records FOR ALL USING (false) WITH CHECK (false)")
        op.execute("CREATE POLICY k2_student_request_portrait_deletion ON public.biometric_deletion_records FOR INSERT WITH CHECK (false)")
        _drop_policy("attendance_sessions", "k2_attendance_sessions_access")
        op.execute("CREATE POLICY k2_dept_isolation_sessions ON public.attendance_sessions FOR ALL USING (false) WITH CHECK (false)")
        op.execute("CREATE POLICY k2_worker_sessions_all ON public.attendance_sessions FOR ALL USING (false) WITH CHECK (false)")
        _drop_policy("users", "k2_users_select")
        op.execute("CREATE POLICY k2_account_read ON public.users FOR SELECT USING (false)")
        op.execute("CREATE POLICY k2_worker_sysadmin_select ON public.users FOR SELECT USING (false)")
        _drop_policy("audit_events", "k2_audit_events_app_insert")
        for pol in (
            "attendance_report_audit_insert",
            "mfa_account_audit",
            "account_grant_audit",
            "auth_session_audit",
            "k2_account_audit",
        ):
            op.execute(f"CREATE POLICY {pol} ON public.audit_events FOR INSERT WITH CHECK (false)")
        for pol in (
            "k2_worker_heartbeats_select", "k2_worker_heartbeats_insert",
            "k2_worker_heartbeats_update", "k2_worker_heartbeats_delete",
        ):
            _drop_policy("worker_heartbeats", pol)
        op.execute("CREATE POLICY k2_app_readiness_workers ON public.worker_heartbeats FOR SELECT USING (false)")
        op.execute("CREATE POLICY k2_worker_heartbeats_all ON public.worker_heartbeats FOR ALL USING (false) WITH CHECK (false)")
    op.create_index("idx_biometric_del_student", "biometric_deletion_records", ["student_id"])
