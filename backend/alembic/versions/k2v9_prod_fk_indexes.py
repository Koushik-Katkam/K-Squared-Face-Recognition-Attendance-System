"""Add missing FK/filter indexes identified by the production-concerns audit.

Hot paths filtered/joined on columns with no index (receipts by session,
batches by session, evidence by frame, sessions by offering, students by
cohort, jobs by frame/session, substitutions by original faculty), and the
vision-job claim index did not match the claim query's ORDER BY created_at.
All creates are inspector-guarded so the migration is a no-op on databases
built via create_all (dev) where the ORM already created them.
"""

from alembic import op
import sqlalchemy as sa

revision = "k2v9_prod_fk_indexes"
down_revision = "k2v9_sync_outbox_rls"
branch_labels = None
depends_on = None

# (index_name, table, columns)
_NEW_INDEXES = [
    ("ix_capture_batches_session_id", "capture_batches", ["session_id"]),
    ("ix_face_evidences_frame_id", "face_evidences", ["frame_id"]),
    ("idx_commit_receipt_session_version", "commit_receipts", ["session_id", "receipt_version", "committed_at"]),
    ("ix_vision_jobs_frame_id", "vision_jobs", ["frame_id"]),
    ("ix_vision_jobs_session_id", "vision_jobs", ["session_id"]),
    ("ix_attendance_sessions_offering_id", "attendance_sessions", ["offering_id"]),
    ("ix_students_cohort_id", "students", ["cohort_id"]),
    ("ix_users_department_id", "users", ["department_id"]),
    ("idx_substitution_original", "faculty_substitutions", ["original_faculty_id", "substitution_date", "status"]),
]


def _existing_indexes(inspector, table: str) -> set:
    try:
        return {ix["name"] for ix in inspector.get_indexes(table)}
    except sa.exc.NoSuchTableError:
        return set()


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for name, table, columns in _NEW_INDEXES:
        if inspector.has_table(table) and name not in _existing_indexes(inspector, table):
            op.create_index(name, table, columns, unique=False)
    # Rebuild the job claim index to match claim_jobs(): filter on
    # (status, lease_expires_at), order by created_at.
    if inspector.has_table("vision_jobs"):
        existing = _existing_indexes(inspector, "vision_jobs")
        if "idx_job_claim_scan" in existing:
            op.drop_index("idx_job_claim_scan", table_name="vision_jobs")
        op.create_index(
            "idx_job_claim_scan", "vision_jobs",
            ["status", "lease_expires_at", "created_at"], unique=False,
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("vision_jobs"):
        existing = _existing_indexes(inspector, "vision_jobs")
        if "idx_job_claim_scan" in existing:
            op.drop_index("idx_job_claim_scan", table_name="vision_jobs")
        op.create_index(
            "idx_job_claim_scan", "vision_jobs",
            ["status", "lease_expires_at", "attempt_count"], unique=False,
        )
    for name, table, _columns in reversed(_NEW_INDEXES):
        if inspector.has_table(table) and name in _existing_indexes(inspector, table):
            # ix_users_department_id predates this migration; leave it in place.
            if name == "ix_users_department_id":
                continue
            op.drop_index(name, table_name=table)
