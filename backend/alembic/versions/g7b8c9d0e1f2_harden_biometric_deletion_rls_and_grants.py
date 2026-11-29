"""Harden biometric_deletion_records RLS with department scoping and k2_worker grants (NEW-38).

Revision ID: g7b8c9d0e1f2
Revises: f6a7b8c9d0e1
Create Date: 2026-11-29 23:30:00.000000
"""

from typing import Sequence, Union
from alembic import op

revision: str = "g7b8c9d0e1f2"
down_revision: Union[str, None] = "f6a7b8c9d0e1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'k2_worker') THEN
                GRANT SELECT, INSERT, UPDATE ON public.biometric_deletion_records TO k2_worker;
            END IF;

            DROP POLICY IF EXISTS k2_admin_biometric_del_policy ON public.biometric_deletion_records;

            CREATE POLICY k2_admin_biometric_del_policy ON public.biometric_deletion_records
            FOR ALL
            USING (
                current_setting('app.bypass_rls', true) = 'on'
                OR current_user = 'k2_worker'
                OR current_setting('app.current_role', true) IN ('DEVELOPER', 'SUPER_ADMIN', 'WORKER')
                OR (
                    current_setting('app.current_role', true) IN ('ADMIN', 'SUB_ADMIN')
                    AND EXISTS (
                        SELECT 1 FROM public.students s
                        JOIN public.cohorts c ON c.id = s.cohort_id
                        WHERE s.id = biometric_deletion_records.student_id
                          AND c.department_id = current_setting('app.current_department_id', true)
                    )
                )
            )
            WITH CHECK (
                current_setting('app.bypass_rls', true) = 'on'
                OR current_user = 'k2_worker'
                OR current_setting('app.current_role', true) IN ('DEVELOPER', 'SUPER_ADMIN', 'WORKER')
                OR (
                    current_setting('app.current_role', true) IN ('ADMIN', 'SUB_ADMIN')
                    AND EXISTS (
                        SELECT 1 FROM public.students s
                        JOIN public.cohorts c ON c.id = s.cohort_id
                        WHERE s.id = biometric_deletion_records.student_id
                          AND c.department_id = current_setting('app.current_department_id', true)
                    )
                )
            );
        END $$;
        """
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    op.execute(
        """
        DO $$
        BEGIN
            DROP POLICY IF EXISTS k2_admin_biometric_del_policy ON public.biometric_deletion_records;
            CREATE POLICY k2_admin_biometric_del_policy ON public.biometric_deletion_records
            FOR ALL
            USING (
                current_setting('app.bypass_rls', true) = 'on'
                OR current_setting('app.current_role', true) IN ('DEVELOPER', 'SUPER_ADMIN', 'ADMIN', 'WORKER')
            )
            WITH CHECK (
                current_setting('app.bypass_rls', true) = 'on'
                OR current_setting('app.current_role', true) IN ('DEVELOPER', 'SUPER_ADMIN', 'ADMIN', 'WORKER')
            );
        END $$;
        """
    )
