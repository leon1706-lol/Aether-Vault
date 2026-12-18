"""Accounts, sign-in links, devices — v1.11.0

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-16

Platform tables belong to no workspace: row-level security lets only the bypass session see them,
because 0015 grants the app role access to every new table automatically.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0020"
down_revision: Union[str, None] = "0019"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_VISIBLE = """
    current_setting('app.bypass_rls', true) = 'true'
"""


def _secure(tables) -> None:
    for table in tables:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY platform_only ON {table} USING ({_VISIBLE}) WITH CHECK ({_VISIBLE})")


def upgrade() -> None:
    op.add_column("users", sa.Column("account_id", sa.String(), nullable=True))
    op.create_index("ix_users_account_id", "users", ["account_id"])
    op.add_column("sessions", sa.Column("account_id", sa.String(), nullable=True))
    op.create_index("ix_sessions_account_id", "sessions", ["account_id"])
    op.add_column("sessions", sa.Column("family", sa.String(), nullable=True))
    op.create_index("ix_sessions_family", "sessions", ["family"])
    op.create_table(
        "accounts",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("email", sa.String(), nullable=True, unique=True),
        sa.Column("username", sa.String(), nullable=True, unique=True),
        sa.Column("email_verified_at", sa.DateTime(), nullable=True),
        sa.Column("password_hash", sa.String(), nullable=True),
        sa.Column("display_name", sa.String(), nullable=True),
        sa.Column("platform_role", sa.String(), nullable=True),
        sa.Column("totp_secret", sa.String(), nullable=True),
        sa.Column("totp_enabled_at", sa.DateTime(), nullable=True),
        sa.Column("locale", sa.String(), nullable=False, server_default="en"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(now() at time zone 'utc')")),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.Column("last_login_at", sa.DateTime(), nullable=True),
        sa.Column("suspended_at", sa.DateTime(), nullable=True),
        sa.Column("deletion_requested_at", sa.DateTime(), nullable=True),
    )
    op.create_table(
        "email_outbox",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("to_address", sa.String(), nullable=False),
        sa.Column("subject", sa.String(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(now() at time zone 'utc')")),
        sa.Column("send_after", sa.DateTime(), nullable=False, server_default=sa.text("(now() at time zone 'utc')")),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.String(), nullable=True),
    )
    op.create_index("ix_email_outbox_send_after", "email_outbox", ["send_after"])
    op.create_table(
        "spent_refresh_tokens",
        sa.Column("token_hash", sa.String(), primary_key=True),
        sa.Column("family", sa.String(), nullable=False),
        sa.Column("spent_at", sa.DateTime(), nullable=False, server_default=sa.text("(now() at time zone 'utc')")),
    )
    op.create_index("ix_spent_refresh_tokens_family", "spent_refresh_tokens", ["family"])
    op.create_table(
        "account_identities",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("account_id", sa.String(), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("subject", sa.String(), nullable=False),
        sa.Column("email", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(now() at time zone 'utc')")),
    )
    op.create_index("ix_account_identities_account_id", "account_identities", ["account_id"])
    op.create_index("ix_account_identities_subject", "account_identities", ["provider", "subject"], unique=True)
    op.create_table(
        "devices",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("account_id", sa.String(), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("name", sa.String(), nullable=True),
        sa.Column("machine_hash", sa.String(), nullable=True),
        sa.Column("mac_hash", sa.String(), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(), nullable=False, server_default=sa.text("(now() at time zone 'utc')")),
        sa.Column("last_seen_at", sa.DateTime(), nullable=True),
        sa.Column("owner_trusted_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_devices_account_id", "devices", ["account_id"])
    op.create_index("ix_devices_mac_hash", "devices", ["mac_hash"])
    op.create_index("ix_devices_machine_hash", "devices", ["machine_hash"])
    op.create_table(
        "email_tokens",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("token_hash", sa.String(), nullable=False, unique=True),
        sa.Column("account_id", sa.String(), sa.ForeignKey("accounts.id"), nullable=True),
        sa.Column("email", sa.String(), nullable=False),
        sa.Column("purpose", sa.String(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("used_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(now() at time zone 'utc')")),
    )
    op.create_index("ix_email_tokens_account_id", "email_tokens", ["account_id"])
    _secure(("accounts", "email_outbox", "spent_refresh_tokens", "account_identities", "devices", "email_tokens",))


def downgrade() -> None:
    op.drop_table("email_tokens")
    op.drop_table("devices")
    op.drop_table("account_identities")
    op.drop_table("spent_refresh_tokens")
    op.drop_table("email_outbox")
    op.drop_table("accounts")
    op.drop_index("ix_sessions_family", table_name="sessions")
    op.drop_column("sessions", "family")
    op.drop_index("ix_sessions_account_id", table_name="sessions")
    op.drop_column("sessions", "account_id")
    op.drop_index("ix_users_account_id", table_name="users")
    op.drop_column("users", "account_id")
