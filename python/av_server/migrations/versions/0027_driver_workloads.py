"""AV Driver workloads: cluster issuers, service-account bindings, named mount profiles and the short-lived credentials.

Revision ID: 0027
Revises: 0026
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0027"
down_revision: Union[str, None] = "0026"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_VISIBLE = """
    current_setting('app.bypass_rls', true) = 'true'
    OR tenant_id = COALESCE(NULLIF(current_setting('app.tenant_id', true), ''), '00000000-0000-0000-0000-000000000001')
"""
TABLES = ("workload_issuers", "workload_bindings", "workload_profiles", "workload_tokens")


def _tenant():
    return sa.Column("tenant_id", sa.String(), sa.ForeignKey("tenants.id"), nullable=False)


def _created():
    return sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(now() at time zone 'utc')"))


def upgrade() -> None:
    op.create_table("workload_issuers", sa.Column("id", sa.String(), primary_key=True), _tenant(),
                    sa.Column("name", sa.String(), nullable=False), sa.Column("issuer", sa.String(), nullable=False),
                    sa.Column("audience", sa.String(), nullable=False), sa.Column("jwks_uri", sa.String(), nullable=True),
                    sa.Column("jwks", sa.JSON(), nullable=True), sa.Column("created_by", sa.String(), nullable=False), _created(),
                    sa.UniqueConstraint("tenant_id", "name", name="uq_workload_issuers_name"))
    op.create_table("workload_bindings", sa.Column("id", sa.String(), primary_key=True), _tenant(),
                    sa.Column("issuer_id", sa.String(), sa.ForeignKey("workload_issuers.id", ondelete="CASCADE"), nullable=False),
                    sa.Column("namespace", sa.String(), nullable=False), sa.Column("service_account", sa.String(), nullable=False),
                    sa.Column("project_id", sa.String(), nullable=False), sa.Column("limits", sa.JSON(), nullable=True),
                    sa.Column("created_by", sa.String(), nullable=False), _created(),
                    sa.UniqueConstraint("issuer_id", "namespace", "service_account", "project_id", name="uq_workload_binding"))
    op.create_table("workload_profiles", sa.Column("tenant_id", sa.String(), sa.ForeignKey("tenants.id"), primary_key=True),
                    sa.Column("name", sa.String(), primary_key=True), sa.Column("project_id", sa.String(), nullable=False),
                    sa.Column("refs", sa.JSON(), nullable=False), sa.Column("mode", sa.String(), nullable=False),
                    sa.Column("limits", sa.JSON(), nullable=True), sa.Column("created_by", sa.String(), nullable=False), _created())
    op.create_table("workload_tokens", sa.Column("token_hash", sa.String(), primary_key=True), _tenant(),
                    sa.Column("binding_id", sa.String(), sa.ForeignKey("workload_bindings.id", ondelete="CASCADE"), nullable=False),
                    sa.Column("project_id", sa.String(), nullable=False), sa.Column("subject", sa.String(), nullable=False),
                    sa.Column("expires_at", sa.DateTime(), nullable=False), _created())
    op.create_index("ix_workload_tokens_expires_at", "workload_tokens", ["expires_at"])
    for table in TABLES:
        if table != "workload_profiles":  # its primary key starts with the tenant
            op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({_VISIBLE}) WITH CHECK ({_VISIBLE})")


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
