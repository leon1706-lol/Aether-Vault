"""Tags on refs, tenant suspension timestamp, user soft delete — v1.9.0

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-09

`refs.kind` ("branch" default, or "tag") and `refs.meta` carry annotated tags;
`tenants.suspended_at` records when a tenant was suspended; `users.deleted_at` marks a soft
delete (rows stay so audit attribution survives). All additive: every existing row reads as
an active branch / tenant / user.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0018"
down_revision: Union[str, None] = "0017"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("refs", sa.Column("kind", sa.String(), nullable=False, server_default="branch"))
    op.add_column("refs", sa.Column("meta", sa.JSON(), nullable=True))
    op.add_column("tenants", sa.Column("suspended_at", sa.DateTime(), nullable=True))
    op.add_column("users", sa.Column("deleted_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "deleted_at")
    op.drop_column("tenants", "suspended_at")
    op.drop_column("refs", "meta")
    op.drop_column("refs", "kind")
