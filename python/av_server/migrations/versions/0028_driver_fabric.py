"""AV Driver's cache fabric with a registry as its authority: the group's keys and its member nodes.

Revision ID: 0028
Revises: 0027
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0028"
down_revision: Union[str, None] = "0027"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_VISIBLE = """
    current_setting('app.bypass_rls', true) = 'true'
    OR tenant_id = COALESCE(NULLIF(current_setting('app.tenant_id', true), ''), '00000000-0000-0000-0000-000000000001')
"""
TABLES = ("fabric_authorities", "fabric_members")


def upgrade() -> None:
    op.create_table("fabric_authorities", sa.Column("tenant_id", sa.String(), sa.ForeignKey("tenants.id"), primary_key=True),
                    sa.Column("ca_cert", sa.Text(), nullable=False), sa.Column("ca_key", sa.Text(), nullable=False),
                    sa.Column("signer", sa.Text(), nullable=False), sa.Column("signer_public", sa.String(), nullable=False))
    op.create_table("fabric_members", sa.Column("tenant_id", sa.String(), sa.ForeignKey("tenants.id"), primary_key=True),
                    sa.Column("name", sa.String(), primary_key=True), sa.Column("address", sa.String(), nullable=False),
                    sa.Column("fingerprint", sa.String(), nullable=False), sa.Column("seen_at", sa.DateTime(), nullable=False),
                    sa.Column("revoked", sa.Boolean(), nullable=False, server_default=sa.false()),
                    sa.Column("created_by", sa.String(), nullable=False))
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({_VISIBLE}) WITH CHECK ({_VISIBLE})")


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
