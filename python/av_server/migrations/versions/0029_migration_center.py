"""Organisation migration: connections, batches, jobs, the foreign-user mapping, each job's history and certificates.

Revision ID: 0029
Revises: 0028
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0029"
down_revision: Union[str, None] = "0028"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_VISIBLE = """
    current_setting('app.bypass_rls', true) = 'true'
    OR tenant_id = COALESCE(NULLIF(current_setting('app.tenant_id', true), ''), '00000000-0000-0000-0000-000000000001')
"""
TABLES = ("migration_connections", "migration_batches", "migration_jobs", "migration_identities", "migration_events",
          "migration_certificates")


def _tenant(primary: bool = False) -> sa.Column:
    return sa.Column("tenant_id", sa.String(), sa.ForeignKey("tenants.id"), primary_key=primary, nullable=False,
                     index=not primary)


def upgrade() -> None:
    op.create_table("migration_connections", _tenant(True), sa.Column("name", sa.String(), primary_key=True),
                    sa.Column("kind", sa.String(), nullable=False), sa.Column("url", sa.String(), nullable=False),
                    sa.Column("options", sa.JSON(), nullable=False), sa.Column("secret", sa.Text()),
                    sa.Column("created_by", sa.String(), nullable=False))
    op.create_table("migration_batches", sa.Column("id", sa.String(), primary_key=True), _tenant(),
                    sa.Column("name", sa.String(), nullable=False), sa.Column("window_start", sa.Integer()),
                    sa.Column("window_end", sa.Integer()), sa.Column("max_parallel", sa.Integer(), nullable=False),
                    sa.Column("created_by", sa.String(), nullable=False), sa.Column("created_at", sa.DateTime(), nullable=False))
    op.create_table("migration_jobs", sa.Column("id", sa.String(), primary_key=True), _tenant(),
                    sa.Column("batch_id", sa.String(), sa.ForeignKey("migration_batches.id"), nullable=False, index=True),
                    sa.Column("source", sa.String(), nullable=False), sa.Column("connection", sa.String()),
                    sa.Column("target_project", sa.String(), nullable=False), sa.Column("owner", sa.String(), nullable=False),
                    sa.Column("state", sa.String(), nullable=False), sa.Column("plan", sa.JSON(), nullable=False),
                    sa.Column("plan_hash", sa.String(), nullable=False), sa.Column("approved_hash", sa.String()),
                    sa.Column("requested_by", sa.String(), nullable=False), sa.Column("approved_by", sa.String()),
                    sa.Column("changed_by", sa.String()),
                    sa.Column("attempts", sa.Integer(), nullable=False), sa.Column("lease_worker", sa.String()),
                    sa.Column("lease_until", sa.DateTime()), sa.Column("repeat_minutes", sa.Integer()),
                    sa.Column("next_run", sa.DateTime()), sa.Column("progress", sa.JSON()), sa.Column("report", sa.JSON()),
                    sa.Column("created_at", sa.DateTime(), nullable=False))
    op.create_table("migration_identities", _tenant(True), sa.Column("source", sa.String(), primary_key=True),
                    sa.Column("foreign_user", sa.String(), primary_key=True), sa.Column("username", sa.String(), nullable=False),
                    sa.Column("confirmed_by", sa.String(), nullable=False))
    op.create_table("migration_events", sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True), _tenant(),
                    sa.Column("job_id", sa.String(), sa.ForeignKey("migration_jobs.id"), nullable=False, index=True),
                    sa.Column("ts", sa.DateTime(), nullable=False), sa.Column("kind", sa.String(), nullable=False),
                    sa.Column("who", sa.String(), nullable=False), sa.Column("detail", sa.JSON()))
    op.create_table("migration_certificates", sa.Column("id", sa.String(), primary_key=True), _tenant(True),
                    sa.Column("job_id", sa.String(), sa.ForeignKey("migration_jobs.id"), nullable=False, index=True),
                    sa.Column("project", sa.String(), nullable=False), sa.Column("result", sa.String(), nullable=False),
                    sa.Column("signer", sa.String(), nullable=False), sa.Column("document", sa.JSON(), nullable=False),
                    sa.Column("organisation_signature", sa.Text()), sa.Column("created_at", sa.DateTime(), nullable=False))
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({_VISIBLE}) WITH CHECK ({_VISIBLE})")


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
