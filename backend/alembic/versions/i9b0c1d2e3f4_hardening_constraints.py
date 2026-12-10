"""Add partial unique indexes and outbound send lookup index (SEC-37).

Revision ID: i9b0c1d2e3f4
Revises: h8a9b0c1d2e3
Create Date: 2026-12-10 10:40:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "i9b0c1d2e3f4"
down_revision: Union[str, None] = "h8a9b0c1d2e3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        "uq_contacts_company_email",
        "contacts",
        ["company_id", "email"],
        unique=True,
        postgresql_where=sa.text("email IS NOT NULL"),
    )
    op.create_index(
        "uq_messages_one_inflight_per_target",
        "messages",
        ["target_id"],
        unique=True,
        postgresql_where=sa.text("direction = 'out' AND status IN ('draft', 'approved')"),
    )
    op.create_index(
        "ix_messages_out_sent_at",
        "messages",
        ["direction", "status", "sent_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_messages_out_sent_at", table_name="messages")
    op.drop_index("uq_messages_one_inflight_per_target", table_name="messages")
    op.drop_index("uq_contacts_company_email", table_name="contacts")
