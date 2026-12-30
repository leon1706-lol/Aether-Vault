"""Legal hold: which projects' data may not be removed.

Revision ID: 0030
Revises: 0029
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0030"
down_revision: Union[str, None] = "0029"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_VISIBLE = """
    current_setting('app.bypass_rls', true) = 'true'
    OR tenant_id = COALESCE(NULLIF(current_setting('app.tenant_id', true), ''), '00000000-0000-0000-0000-000000000001')
"""


def upgrade() -> None:
    op.create_table("legal_holds", sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
                    sa.Column("tenant_id", sa.String(), sa.ForeignKey("tenants.id"), nullable=False, index=True),
                    sa.Column("project_id", sa.String(), nullable=False), sa.Column("reason", sa.Text(), nullable=False),
                    sa.Column("set_by", sa.String(), nullable=False), sa.Column("created_at", sa.DateTime(), nullable=False),
                    sa.Column("released_at", sa.DateTime()), sa.Column("released_by", sa.String()),
                    sa.Column("release_reason", sa.Text()))
    op.create_index("uq_legal_holds_active", "legal_holds", ["tenant_id", "project_id"], unique=True,
                    postgresql_where=sa.text("released_at IS NULL"))
    op.execute("ALTER TABLE legal_holds ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE legal_holds FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY tenant_isolation ON legal_holds USING ({_VISIBLE}) WITH CHECK ({_VISIBLE})")


def downgrade() -> None:
    op.drop_table("legal_holds")
