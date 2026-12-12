"""Add students.updated_at for bidirectional E2EE incremental sync."""

from alembic import op
import sqlalchemy as sa

revision = "k2v9_student_sync_updated_at"
down_revision = "k2v9_supabase_lint_hardening"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    cols = {c["name"] for c in insp.get_columns("students")}
    if "updated_at" not in cols:
        op.add_column(
            "students",
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.execute("UPDATE students SET updated_at = COALESCE(created_at, CURRENT_TIMESTAMP)")
        with op.batch_alter_table("students") as batch_op:
            batch_op.alter_column(
                "updated_at",
                existing_type=sa.DateTime(timezone=True),
                nullable=False,
            )
        op.create_index("ix_students_updated_at", "students", ["updated_at"], unique=False)


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    idxs = {i["name"] for i in insp.get_indexes("students")}
    if "ix_students_updated_at" in idxs:
        op.drop_index("ix_students_updated_at", table_name="students")
    cols = {c["name"] for c in insp.get_columns("students")}
    if "updated_at" in cols:
        with op.batch_alter_table("students") as batch_op:
            batch_op.drop_column("updated_at")
