"""Comments, alerts, own storage, trash, public pages, company rules — v1.11.0

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-16

Each row belongs to a workspace; row-level security filters by `tenant_id` as in 0013.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0023"
down_revision: Union[str, None] = "0022"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_VISIBLE = """
    current_setting('app.bypass_rls', true) = 'true'
    OR tenant_id = COALESCE(NULLIF(current_setting('app.tenant_id', true), ''), '00000000-0000-0000-0000-000000000001')
"""


def _secure(tables) -> None:
    for table in tables:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({_VISIBLE}) WITH CHECK ({_VISIBLE})")


def upgrade() -> None:
    op.add_column("projects", sa.Column("deleted_at", sa.DateTime(), nullable=True))
    op.add_column("refs", sa.Column("deleted_at", sa.DateTime(), nullable=True))
    op.add_column("audit_log", sa.Column("pruned_prev", sa.String(), nullable=True))
    op.create_table(
        "comments",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("tenant_id", sa.String(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("project_id", sa.String(), nullable=False),
        sa.Column("target_kind", sa.String(), nullable=False),
        sa.Column("target_id", sa.String(), nullable=False),
        sa.Column("author", sa.String(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(now() at time zone 'utc')")),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.Column("resolved_by", sa.String(), nullable=True),
    )
    op.create_index("ix_comments_project_id", "comments", ["project_id"])
    op.create_index("ix_comments_target_id", "comments", ["target_id"])
    op.create_index("ix_comments_tenant_id", "comments", ["tenant_id"])
    op.create_table(
        "notification_rules",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("tenant_id", sa.String(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("project_id", sa.String(), nullable=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("config", sa.JSON(), nullable=True),
        sa.Column("channel", sa.String(), nullable=False),
        sa.Column("target", sa.String(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("created_by", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(now() at time zone 'utc')")),
        sa.Column("last_fired_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_notification_rules_tenant_id", "notification_rules", ["tenant_id"])
    op.create_table(
        "org_rules",
        sa.Column("tenant_id", sa.String(), sa.ForeignKey("tenants.id"), primary_key=True),
        sa.Column("rules", sa.JSON(), nullable=False),
        sa.Column("updated_by", sa.String(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
    )
    op.create_table(
        "public_pages",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("tenant_id", sa.String(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("project_id", sa.String(), nullable=False),
        sa.Column("slug", sa.String(), nullable=False, unique=True),
        sa.Column("created_by", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(now() at time zone 'utc')")),
        sa.Column("withdrawn_at", sa.DateTime(), nullable=True),
        sa.Column("reports", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index("ix_public_pages_tenant_id", "public_pages", ["tenant_id"])
    op.create_table(
        "storage_backends",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("tenant_id", sa.String(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(now() at time zone 'utc')")),
        sa.Column("verified_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_storage_backends_tenant_id", "storage_backends", ["tenant_id"])
    op.create_table(
        "trash",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("tenant_id", sa.String(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column("deleted_by", sa.String(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=False, server_default=sa.text("(now() at time zone 'utc')")),
        sa.Column("purge_at", sa.DateTime(), nullable=False),
        sa.Column("restored_at", sa.DateTime(), nullable=True),
        sa.Column("purged_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_trash_purge_at", "trash", ["purge_at"])
    op.create_index("ix_trash_tenant_id", "trash", ["tenant_id"])
    op.create_table(
        "mentions",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("tenant_id", sa.String(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("comment_id", sa.String(), sa.ForeignKey("comments.id"), nullable=False),
        sa.Column("username", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(now() at time zone 'utc')")),
        sa.Column("seen_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_mentions_comment_id", "mentions", ["comment_id"])
    op.create_index("ix_mentions_tenant_id", "mentions", ["tenant_id"])
    op.create_index("ix_mentions_username", "mentions", ["username"])
    op.create_table(
        "object_locations",
        sa.Column("tenant_id", sa.String(), sa.ForeignKey("tenants.id"), primary_key=True),
        sa.Column("hash", sa.String(), primary_key=True),
        sa.Column("backend_id", sa.String(), sa.ForeignKey("storage_backends.id"), nullable=True),
        sa.Column("tier", sa.String(), nullable=False, server_default="hot"),
        sa.Column("restore_requested_at", sa.DateTime(), nullable=True),
        sa.Column("restored_until", sa.DateTime(), nullable=True),
    )
    _secure(("comments", "notification_rules", "org_rules", "public_pages", "storage_backends", "trash", "mentions", "object_locations",))


def downgrade() -> None:
    op.drop_table("object_locations")
    op.drop_table("mentions")
    op.drop_table("trash")
    op.drop_table("storage_backends")
    op.drop_table("public_pages")
    op.drop_table("org_rules")
    op.drop_table("notification_rules")
    op.drop_table("comments")
    op.drop_column("audit_log", "pruned_prev")
    op.drop_column("refs", "deleted_at")
    op.drop_column("projects", "deleted_at")
