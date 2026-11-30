"""Record individual biometric consent decisions. Existing profiles confer no grant."""
from alembic import op
import sqlalchemy as sa

revision = "j0e1f2a3b4c5"
down_revision = "i9d0e1f2a3b4"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("enrollment_profiles", sa.Column("provenance_verified", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table(
        "biometric_consent_revisions",
        sa.Column("student_id", sa.String(36), sa.ForeignKey("students.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("revision", sa.Integer(), primary_key=True),
        sa.Column("granted", sa.Boolean(), nullable=False),
        sa.Column("notice_version", sa.String(64), nullable=False),
        sa.Column("purpose", sa.String(64), nullable=False),
        sa.Column("recorded_by", sa.String(36), nullable=False),
        sa.Column("source", sa.String(100), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
    )
    if op.get_bind().dialect.name != "postgresql":
        return
    table = "public.biometric_consent_revisions"
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    role = "current_setting('app.current_role', true)"
    actor = "nullif(current_setting('app.current_user_id', true), '')"
    dept = "nullif(current_setting('app.current_department_id', true), '')"
    self_student = f"""({role} = 'STUDENT' AND student_id = (
        SELECT u.student_id FROM public.users u WHERE u.id = {actor} AND u.role = 'STUDENT'))"""
    admin_student = f"""({role} IN ('ADMIN','SUB_ADMIN') AND EXISTS (
        SELECT 1 FROM public.students s JOIN public.cohorts c ON c.id = s.cohort_id
        WHERE s.id = biometric_consent_revisions.student_id AND c.department_id = {dept}))"""
    teaches = f"""({role} IN ('FACULTY','SUB_ADMIN') AND EXISTS (
        SELECT 1 FROM public.faculty_assignments a JOIN public.faculty f ON f.id = a.faculty_id
        WHERE a.offering_id = enrollments.offering_id AND a.is_active
          AND CURRENT_DATE BETWEEN a.start_date AND a.end_date AND f.user_id = {actor}))"""
    teacher_assignment = teaches.replace("enrollments.offering_id", "e.offering_id")
    faculty_student = f"""EXISTS (
        SELECT 1 FROM public.enrollments e WHERE e.student_id = biometric_consent_revisions.student_id
          AND e.status = 'ACTIVE' AND e.effective_start <= CURRENT_DATE
          AND (e.effective_end IS NULL OR e.effective_end >= CURRENT_DATE) AND {teacher_assignment})"""
    own_dept = f"""({role} IN ('ADMIN','SUB_ADMIN') AND EXISTS (
        SELECT 1 FROM public.cohorts c WHERE c.id = students.cohort_id AND c.department_id = {dept}))"""
    admin_offering = f"""({role} = 'SUPER_ADMIN' OR ({role} = 'ADMIN' AND EXISTS (
        SELECT 1 FROM public.subject_offerings o JOIN public.subjects sub ON sub.id = o.subject_id
        WHERE o.id = enrollments.offering_id AND sub.department_id = {dept})))"""
    export_offering = "audit_events.before_state ->> 'offering_id'"
    export_allowed = (f"({admin_offering} OR {teaches})").replace("enrollments.offering_id", f"({export_offering})")
    enrolled_student = faculty_student.replace("biometric_consent_revisions.student_id", "students.id")
    can_read = f"({role} = 'SUPER_ADMIN' OR {self_student} OR {admin_student} OR {faculty_student})"
    can_append = f"(({role} = 'SUPER_ADMIN' OR {self_student} OR ({role} = 'ADMIN' AND {admin_student})) AND recorded_by = {actor})"

    # Separate policy roles so a worker reading the grant set never needs access
    # to users, assignments or the individual enrollment tables.
    op.execute(f"""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='k2_app') THEN
            GRANT SELECT, INSERT ON {table} TO k2_app;
            REVOKE UPDATE, DELETE ON {table} FROM k2_app;
            CREATE POLICY consent_read ON {table} FOR SELECT TO k2_app USING ({can_read});
            CREATE POLICY consent_append ON {table} FOR INSERT TO k2_app WITH CHECK ({can_append});
            CREATE POLICY consent_enrolled_lookup ON public.enrollments FOR SELECT TO k2_app USING (
                ({teaches} OR {admin_offering}) AND status = 'ACTIVE' AND effective_start <= CURRENT_DATE
                AND (effective_end IS NULL OR effective_end >= CURRENT_DATE));
            CREATE POLICY consent_offering_students ON public.students FOR SELECT TO k2_app USING ({enrolled_student});
            CREATE POLICY consent_model_read ON public.model_artifacts FOR SELECT TO k2_app USING (
                {role} IN ('FACULTY','SUB_ADMIN','ADMIN','SUPER_ADMIN') AND task = 'RECOGNITION' AND approval_status = 'APPROVED');
            CREATE POLICY consent_pack_profiles ON public.enrollment_profiles FOR SELECT TO k2_app USING (
                is_active AND provenance_verified AND EXISTS (
                    SELECT 1 FROM public.biometric_consent_revisions c
                    WHERE c.student_id = enrollment_profiles.student_id AND c.granted
                      AND c.purpose = 'CLASSROOM_ATTENDANCE_RECOGNITION' AND c.notice_version = 'DPDP_ACT_2023_V1'
                      AND c.revision = (SELECT max(latest.revision) FROM public.biometric_consent_revisions latest
                                        WHERE latest.student_id = c.student_id))
                AND {role} IN ('FACULTY','SUB_ADMIN','ADMIN','SUPER_ADMIN'));
            CREATE POLICY consent_pack_audit ON public.audit_events FOR INSERT TO k2_app WITH CHECK (
                session_id IS NULL AND action = 'CLASS_PACK_EXPORTED' AND actor_id = {actor} AND {export_allowed});
            CREATE POLICY consent_dept_student ON public.students FOR SELECT TO k2_app USING ({own_dept});
            CREATE POLICY consent_dept_lock ON public.students FOR UPDATE TO k2_app
                USING ({role} = 'ADMIN' AND {own_dept}) WITH CHECK (false);
        END IF;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='k2_worker') THEN
            GRANT SELECT ON {table} TO k2_worker;
            CREATE POLICY consent_worker_read ON {table} FOR SELECT TO k2_worker USING (true);
        END IF;
    END $$""")


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP POLICY IF EXISTS consent_pack_audit ON public.audit_events")
        op.execute("DROP POLICY IF EXISTS consent_pack_profiles ON public.enrollment_profiles")
        op.execute("DROP POLICY IF EXISTS consent_model_read ON public.model_artifacts")
        op.execute("DROP POLICY IF EXISTS consent_offering_students ON public.students")
        op.execute("DROP POLICY IF EXISTS consent_dept_lock ON public.students")
        op.execute("DROP POLICY IF EXISTS consent_dept_student ON public.students")
        op.execute("DROP POLICY IF EXISTS consent_enrolled_lookup ON public.enrollments")
    op.drop_table("biometric_consent_revisions")
    op.drop_column("enrollment_profiles", "provenance_verified")
