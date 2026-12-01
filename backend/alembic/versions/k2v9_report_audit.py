"""Allow scoped attendance export evidence under the API database role."""

from alembic import op

revision = "k2v9_report_audit"
down_revision = "k2v9_manual_attendance"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("""
        CREATE POLICY attendance_report_audit_insert ON public.audit_events FOR INSERT WITH CHECK (
            current_user = 'k2_app'
            AND actor_id = current_setting('app.current_user_id', true)
            AND action = 'ATTENDANCE_REPORT_EXPORTED'
            AND session_id IS NULL
            AND after_state ->> 'format' IN ('CSV', 'XLSX', 'CORRECTIONS_CSV')
            AND after_state ->> 'sha256' ~ '^[0-9a-f]{64}$'
            AND EXISTS (
                SELECT 1 FROM public.subject_offerings offering
                JOIN public.subjects subject ON subject.id = offering.subject_id
                WHERE offering.id = after_state ->> 'offering_id' AND (
                    current_setting('app.current_role', true) = 'SUPER_ADMIN'
                    OR (
                        current_setting('app.current_role', true) IN ('ADMIN', 'SUB_ADMIN')
                        AND subject.department_id = current_setting('app.current_department_id', true)
                    )
                    OR (
                        current_setting('app.current_role', true) = 'FACULTY'
                        AND EXISTS (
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
    """)


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP POLICY attendance_report_audit_insert ON public.audit_events")
