"""Add rate_limit_buckets table for multi-instance rate limiting (SEC-39).

Revision ID: j0c1d2e3f4a5
Revises: i9b0c1d2e3f4
Create Date: 2026-12-10 12:45:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "j0c1d2e3f4a5"
down_revision: Union[str, None] = "i9b0c1d2e3f4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "rate_limit_buckets",
        sa.Column("key", sa.String(length=128), primary_key=True),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False, server_default="1"),
    )


def downgrade() -> None:
    op.drop_table("rate_limit_buckets")
