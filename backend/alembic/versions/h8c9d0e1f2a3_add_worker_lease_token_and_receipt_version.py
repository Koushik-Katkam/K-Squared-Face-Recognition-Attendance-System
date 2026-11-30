"""Add worker lease_token fencing and versioned correction commit receipts (NEW-57, NEW-58).

Revision ID: h8c9d0e1f2a3
Revises: g7b8c9d0e1f2
Create Date: 2026-11-30 12:55:00.000000
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


revision: str = "h8c9d0e1f2a3"
down_revision: Union[str, None] = "g7b8c9d0e1f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_exists(table_name: str, column_name: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    return any(col["name"] == column_name for col in inspector.get_columns(table_name))


def upgrade() -> None:
    if not _column_exists("vision_jobs", "lease_token"):
        op.add_column("vision_jobs", sa.Column("lease_token", sa.String(length=64), nullable=True))

    if not _column_exists("commit_receipts", "receipt_version"):
        op.add_column(
            "commit_receipts",
            sa.Column("receipt_version", sa.Integer(), nullable=False, server_default="1"),
        )
    if not _column_exists("commit_receipts", "parent_receipt_id"):
        op.add_column(
            "commit_receipts",
            sa.Column("parent_receipt_id", sa.String(length=36), nullable=True),
        )


def downgrade() -> None:
    if _column_exists("commit_receipts", "parent_receipt_id"):
        op.drop_column("commit_receipts", "parent_receipt_id")
    if _column_exists("commit_receipts", "receipt_version"):
        op.drop_column("commit_receipts", "receipt_version")
    if _column_exists("vision_jobs", "lease_token"):
        op.drop_column("vision_jobs", "lease_token")
