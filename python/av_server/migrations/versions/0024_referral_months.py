"""When a referral's free month reached the payment provider.

Revision ID: 0024
Revises: 0023
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0024"
down_revision: Union[str, None] = "0023"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COLUMNS = ("referrer_applied_at", "friend_applied_at")


def upgrade() -> None:
    for name in _COLUMNS:
        op.add_column("referrals", sa.Column(name, sa.DateTime(), nullable=True))


def downgrade() -> None:
    for name in _COLUMNS:
        op.drop_column("referrals", name)
