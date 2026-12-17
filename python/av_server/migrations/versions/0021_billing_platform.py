"""Trials, owner keys, billing events, price book, jobs — v1.11.0

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-16

Platform tables belong to no workspace: row-level security lets only the bypass session see them,
because 0015 grants the app role access to every new table automatically.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0021"
down_revision: Union[str, None] = "0020"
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
    op.create_table(
        "billing_events",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("event_id", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(), nullable=True),
        sa.Column("received_at", sa.DateTime(), nullable=False, server_default=sa.text("(now() at time zone 'utc')")),
        sa.Column("payload", sa.JSON(), nullable=True),
    )
    op.create_index("ix_billing_events_unique", "billing_events", ["provider", "event_id"], unique=True)
    op.create_table(
        "job_runs",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("period", sa.String(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False, server_default=sa.text("(now() at time zone 'utc')")),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("error", sa.String(), nullable=True),
    )
    op.create_index("ix_job_runs_unique", "job_runs", ["name", "period"], unique=True)
    op.create_table(
        "price_book",
        sa.Column("key", sa.String(), primary_key=True),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
    )
    op.create_table(
        "price_changes",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("old", sa.JSON(), nullable=True),
        sa.Column("new", sa.JSON(), nullable=False),
        sa.Column("actor", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(now() at time zone 'utc')")),
        sa.Column("effective_at", sa.DateTime(), nullable=False),
        sa.Column("undone_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_price_changes_key", "price_changes", ["key"])
    op.create_table(
        "discount_slots",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("program", sa.String(), nullable=False),
        sa.Column("slot", sa.Integer(), nullable=False),
        sa.Column("workspace_id", sa.String(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("reserved_at", sa.DateTime(), nullable=False, server_default=sa.text("(now() at time zone 'utc')")),
        sa.Column("confirmed_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_discount_slots_unique", "discount_slots", ["program", "slot"], unique=True)
    op.create_table(
        "owner_key_resets",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("account_id", sa.String(), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("code_hash", sa.String(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("approved_at", sa.DateTime(), nullable=True),
        sa.Column("used_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(now() at time zone 'utc')")),
    )
    op.create_index("ix_owner_key_resets_account_id", "owner_key_resets", ["account_id"])
    op.create_table(
        "owner_keys",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("account_id", sa.String(), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("key_hash", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(now() at time zone 'utc')")),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("failed_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("locked_until", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_owner_keys_account_id", "owner_keys", ["account_id"])
    op.create_table(
        "price_consents",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("account_id", sa.String(), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("change_id", sa.String(), sa.ForeignKey("price_changes.id"), nullable=False),
        sa.Column("accepted_at", sa.DateTime(), nullable=False, server_default=sa.text("(now() at time zone 'utc')")),
    )
    op.create_index("ix_price_consents_unique", "price_consents", ["account_id", "change_id"], unique=True)
    op.create_table(
        "referrals",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("code", sa.String(), nullable=False),
        sa.Column("referrer_account_id", sa.String(), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("friend_account_id", sa.String(), sa.ForeignKey("accounts.id"), nullable=True, unique=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(now() at time zone 'utc')")),
        sa.Column("rewarded_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_referrals_code", "referrals", ["code"])
    op.create_index("ix_referrals_referrer_account_id", "referrals", ["referrer_account_id"])
    op.create_table(
        "trials",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("account_id", sa.String(), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("workspace_id", sa.String(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("machine_hash", sa.String(), nullable=True),
        sa.Column("mac_hash", sa.String(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=False, server_default=sa.text("(now() at time zone 'utc')")),
        sa.Column("ends_at", sa.DateTime(), nullable=False),
        sa.Column("reminded", sa.JSON(), nullable=True),
        sa.Column("reset_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_trials_account_id", "trials", ["account_id"])
    op.create_index("ix_trials_mac_hash", "trials", ["mac_hash"])
    op.create_index("ix_trials_machine_hash", "trials", ["machine_hash"])
    op.create_index("ix_trials_workspace_id", "trials", ["workspace_id"])
    _secure(("billing_events", "job_runs", "price_book", "price_changes", "discount_slots", "owner_key_resets", "owner_keys", "price_consents", "referrals", "trials",))


def downgrade() -> None:
    op.drop_table("trials")
    op.drop_table("referrals")
    op.drop_table("price_consents")
    op.drop_table("owner_keys")
    op.drop_table("owner_key_resets")
    op.drop_table("discount_slots")
    op.drop_table("price_changes")
    op.drop_table("price_book")
    op.drop_table("job_runs")
    op.drop_table("billing_events")
