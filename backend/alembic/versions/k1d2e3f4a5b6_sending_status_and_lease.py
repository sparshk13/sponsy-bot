"""Allow 'sending' lease status on messages table for atomic dispatch.

Revision ID: k1d2e3f4a5b6
Revises: j0c1d2e3f4a5
Create Date: 2026-12-10 12:50:00.000000

"""

from typing import Sequence, Union

from alembic import op

revision: str = "k1d2e3f4a5b6"
down_revision: Union[str, None] = "j0c1d2e3f4a5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("ck_messages_status", "messages", type_="check")
    op.create_check_constraint(
        "ck_messages_status",
        "messages",
        "status IN ('draft', 'approved', 'sending', 'sent', 'failed', 'discarded', 'received')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_messages_status", "messages", type_="check")
    op.create_check_constraint(
        "ck_messages_status",
        "messages",
        "status IN ('draft', 'approved', 'sent', 'failed', 'discarded', 'received')",
    )
