"""Accounts, plans and billing. Platform tables: they belong to no workspace, so only the bypass session may
read them. A column pointing at a workspace is named `workspace_id`, so the tenant auto-fill never touches it.
Money is whole cents; times are naive UTC."""
from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, JSON, String, Text

from av_server.tablebase import Base, _created, _key, utcnow_naive


class DBAccount(Base):
    __tablename__ = "accounts"

    id = _key()
    email = Column(String, nullable=True, unique=True)  # stored lower-case
    username = Column(String, nullable=True, unique=True)  # Cooperation accounts need no email
    email_verified_at = Column(DateTime, nullable=True)
    password_hash = Column(String, nullable=True)  # none for OAuth-only accounts
    display_name = Column(String, nullable=True)
    platform_role = Column(String, nullable=True)  # developer | admin
    totp_secret = Column(String, nullable=True)  # encrypted
    totp_enabled_at = Column(DateTime, nullable=True)
    locale = Column(String, nullable=False, default="en", server_default="en")
    created_at = _created()
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)
    last_login_at = Column(DateTime, nullable=True)
    suspended_at = Column(DateTime, nullable=True)
    deletion_requested_at = Column(DateTime, nullable=True)


class DBAccountIdentity(Base):
    __tablename__ = "account_identities"

    id = _key()
    account_id = Column(String, ForeignKey("accounts.id"), nullable=False, index=True)
    provider = Column(String, nullable=False)  # github | google
    subject = Column(String, nullable=False)
    email = Column(String, nullable=True)
    created_at = _created()

    __table_args__ = (Index("ix_account_identities_subject", "provider", "subject", unique=True),)


class DBEmailToken(Base):
    """A mailed link or code. Only hashes are stored."""
    __tablename__ = "email_tokens"

    id = _key()
    token_hash = Column(String, nullable=False, unique=True)
    account_id = Column(String, ForeignKey("accounts.id"), nullable=True, index=True)
    email = Column(String, nullable=False)
    purpose = Column(String, nullable=False)
    payload = Column(JSON, nullable=True)
    attempts = Column(Integer, nullable=False, default=0, server_default="0")
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    created_at = _created()


class DBEmailOutbox(Base):
    __tablename__ = "email_outbox"

    id = _key()
    to_address = Column(String, nullable=False)
    subject = Column(String, nullable=False)
    body = Column(Text, nullable=False)
    created_at = _created()
    send_after = Column(DateTime, nullable=False, default=utcnow_naive, index=True)
    attempts = Column(Integer, nullable=False, default=0, server_default="0")
    sent_at = Column(DateTime, nullable=True)
    last_error = Column(String, nullable=True)


class DBSpentRefreshToken(Base):
    """A refresh token that was already exchanged; seeing it again ends its whole family."""
    __tablename__ = "spent_refresh_tokens"

    token_hash = Column(String, primary_key=True)
    family = Column(String, nullable=False, index=True)
    spent_at = _created()


class DBDevice(Base):
    __tablename__ = "devices"

    id = _key()
    account_id = Column(String, ForeignKey("accounts.id"), nullable=False, index=True)
    name = Column(String, nullable=True)
    machine_hash = Column(String, nullable=True, index=True)
    mac_hash = Column(String, nullable=True, index=True)
    first_seen_at = _created()
    last_seen_at = Column(DateTime, default=utcnow_naive)
    owner_trusted_at = Column(DateTime, nullable=True)


class DBTrial(Base):
    __tablename__ = "trials"

    id = _key()
    account_id = Column(String, ForeignKey("accounts.id"), nullable=False, index=True)
    workspace_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    machine_hash = Column(String, nullable=True, index=True)
    mac_hash = Column(String, nullable=True, index=True)
    started_at = _created()
    ends_at = Column(DateTime, nullable=False)
    reminded = Column(JSON, nullable=True)
    reset_at = Column(DateTime, nullable=True)  # an admin cleared a false match


class DBOwnerKey(Base):
    __tablename__ = "owner_keys"

    id = _key()
    account_id = Column(String, ForeignKey("accounts.id"), nullable=False, index=True)
    key_hash = Column(String, nullable=False)
    created_at = _created()
    revoked_at = Column(DateTime, nullable=True)
    failed_attempts = Column(Integer, nullable=False, default=0, server_default="0")
    locked_until = Column(DateTime, nullable=True)


class DBOwnerKeyReset(Base):
    __tablename__ = "owner_key_resets"

    id = _key()
    account_id = Column(String, ForeignKey("accounts.id"), nullable=False, index=True)
    code_hash = Column(String, nullable=False)
    attempts = Column(Integer, nullable=False, default=0, server_default="0")
    expires_at = Column(DateTime, nullable=False)
    approved_at = Column(DateTime, nullable=True)
    used_at = Column(DateTime, nullable=True)
    created_at = _created()


class DBBillingEvent(Base):
    __tablename__ = "billing_events"

    id = _key()
    provider = Column(String, nullable=False)
    event_id = Column(String, nullable=False)
    kind = Column(String, nullable=False)
    occurred_at = Column(DateTime, nullable=True)
    received_at = _created()
    payload = Column(JSON, nullable=True)

    __table_args__ = (Index("ix_billing_events_unique", "provider", "event_id", unique=True),)


class DBPriceBook(Base):
    """Current overrides of the shipped catalog, one row per plan, discount or service."""
    __tablename__ = "price_book"

    key = Column(String, primary_key=True)
    data = Column(JSON, nullable=False)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)


class DBPriceChange(Base):
    __tablename__ = "price_changes"

    id = _key()
    key = Column(String, nullable=False, index=True)
    old = Column(JSON, nullable=True)
    new = Column(JSON, nullable=False)
    actor = Column(String, nullable=False)
    created_at = _created()
    effective_at = Column(DateTime, nullable=False)  # existing companies pay the new price from here
    undone_at = Column(DateTime, nullable=True)


class DBPriceConsent(Base):
    __tablename__ = "price_consents"

    id = _key()
    account_id = Column(String, ForeignKey("accounts.id"), nullable=False)
    change_id = Column(String, ForeignKey("price_changes.id"), nullable=False)
    accepted_at = _created()

    __table_args__ = (Index("ix_price_consents_unique", "account_id", "change_id", unique=True),)


class DBJobRun(Base):
    """One claim per job and period, so several servers run each job once."""
    __tablename__ = "job_runs"

    id = _key()
    name = Column(String, nullable=False)
    period = Column(String, nullable=False)
    started_at = _created()
    finished_at = Column(DateTime, nullable=True)
    error = Column(String, nullable=True)

    __table_args__ = (Index("ix_job_runs_unique", "name", "period", unique=True),)


class DBDiscountSlot(Base):
    __tablename__ = "discount_slots"

    id = _key()
    program = Column(String, nullable=False)
    slot = Column(Integer, nullable=False)
    workspace_id = Column(String, ForeignKey("tenants.id"), nullable=False)
    reserved_at = _created()
    confirmed_at = Column(DateTime, nullable=True)

    __table_args__ = (Index("ix_discount_slots_unique", "program", "slot", unique=True),)


class DBReferral(Base):
    __tablename__ = "referrals"

    id = _key()
    code = Column(String, nullable=False, index=True)
    referrer_account_id = Column(String, ForeignKey("accounts.id"), nullable=False, index=True)
    friend_account_id = Column(String, ForeignKey("accounts.id"), nullable=True, unique=True)
    created_at = _created()
    rewarded_at = Column(DateTime, nullable=True)
    referrer_applied_at = Column(DateTime, nullable=True)  # when the free month reached the provider
    friend_applied_at = Column(DateTime, nullable=True)
