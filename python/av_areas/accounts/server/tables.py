"""Tables of the accounts area: accounts, plans, billing, workspaces, users, roles, tokens, sign-in providers,
sessions, licenses, support and usage. Platform tables belong to no workspace, so only the bypass session may read
them; a column of theirs pointing at a workspace is named `workspace_id`, so the tenant auto-fill never touches
it. Money is whole cents; times are naive UTC."""
from sqlalchemy import BigInteger, Boolean, Column, Date, DateTime, ForeignKey, Index, Integer, JSON, String, Text

from av_server.tablebase import Base, _created, _key, _new_uuid, _tenant, utcnow_naive


class DBTenant(Base):
    """A billing/isolation boundary. `slug` is the human-facing identifier (`av tenant
    show <slug>`); `id` is the UUID every tenant-scoped row's `tenant_id` FK's to."""
    __tablename__ = "tenants"

    id = Column(String, primary_key=True, default=_new_uuid)
    slug = Column(String, nullable=False, unique=True, index=True)
    name = Column(String, nullable=False)
    status = Column(String, nullable=False, default="active")  # active | suspended
    settings = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)
    suspended_at = Column(DateTime, nullable=True)  # v1.9.0


class DBUser(Base):
    """A durable identity — local, SSO-provisioned, or SCIM-provisioned (`source`).
    Replaces nothing: `AV_API_TOKEN`/`AV_AUTH_USERS` (server.py's `.env`-based identities)
    keep working completely unchanged and resolve to DEFAULT_TENANT_ID at runtime — this
    table is the additive path for real multi-user/multi-tenant deployments."""
    __tablename__ = "users"

    id = Column(String, primary_key=True, default=_new_uuid)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    username = Column(String, nullable=False)
    email = Column(String, nullable=True)
    display_name = Column(String, nullable=True)
    status = Column(String, nullable=False, default="active")  # active | suspended
    source = Column(String, nullable=False, default="local")  # local | sso | scim
    external_id = Column(String, nullable=True, index=True)  # SCIM externalId
    created_at = Column(DateTime, default=utcnow_naive)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)
    last_login_at = Column(DateTime, nullable=True)
    deleted_at = Column(DateTime, nullable=True)  # v1.9.0: soft delete, attribution survives
    account_id = Column(String, nullable=True, index=True)  # the cloud or Cooperation account behind this user

    __table_args__ = (
        Index("ix_users_tenant_username", "tenant_id", "username", unique=True),
        Index("ix_users_tenant_email", "tenant_id", "email", unique=True),
    )


class DBUserIdentity(Base):
    """One external-IdP identity linked to a local `DBUser` — a user may hold identities
    at more than one provider (an OIDC `sub` from one IdP, a SAML NameID from another)."""
    __tablename__ = "user_identities"

    id = Column(String, primary_key=True, default=_new_uuid)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    provider_id = Column(String, nullable=False, index=True)
    issuer = Column(String, nullable=False)
    subject = Column(String, nullable=False)
    email = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)

    __table_args__ = (
        Index("ix_user_identities_provider_subject", "provider_id", "subject", unique=True),
    )


class DBGroup(Base):
    """An IdP/SCIM group, mapped to roles via `role_bindings` (`subject_type="group"`)."""
    __tablename__ = "groups"

    id = Column(String, primary_key=True, default=_new_uuid)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    external_id = Column(String, nullable=True, index=True)  # SCIM externalId
    source = Column(String, nullable=False, default="local")  # local | sso | scim
    created_at = Column(DateTime, default=utcnow_naive)


class DBGroupMember(Base):
    __tablename__ = "group_members"

    group_id = Column(String, ForeignKey("groups.id"), primary_key=True)
    user_id = Column(String, ForeignKey("users.id"), primary_key=True)
    created_at = Column(DateTime, default=utcnow_naive)


class DBRole(Base):
    """A named bundle of permissions expressed in the existing scope vocabulary
    (`require_scope()`'s scope strings), not a parallel permission system. `tenant_id`
    NULL marks a built-in role shared by every tenant; non-null is a tenant's own
    custom role."""
    __tablename__ = "roles"

    id = Column(String, primary_key=True, default=_new_uuid)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=True, index=True)
    name = Column(String, nullable=False)
    description = Column(String, nullable=True)
    permissions = Column(JSON, nullable=False, default=list)  # ["improver:write", "review", ...]
    builtin = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=utcnow_naive)

    __table_args__ = (Index("ix_roles_tenant_name", "tenant_id", "name", unique=True),)


class DBRoleBinding(Base):
    """Grants a role to a user/group/token, at tenant or project scope. The permission
    resolver (`identity.py::resolve_principal`) unions every binding's role's
    `permissions` that apply to the resolved subject."""
    __tablename__ = "role_bindings"

    id = Column(String, primary_key=True, default=_new_uuid)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    subject_type = Column(String, nullable=False)  # user | group | token
    subject_id = Column(String, nullable=False)
    role_id = Column(String, ForeignKey("roles.id"), nullable=False)
    scope_type = Column(String, nullable=False, default="tenant")  # tenant | project
    scope_id = Column(String, nullable=True)  # a project_id when scope_type == "project"
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)

    __table_args__ = (
        Index("ix_role_bindings_subject", "tenant_id", "subject_type", "subject_id"),
    )


class DBApiToken(Base):
    """A DB-backed bearer token — the remote-administrable alternative to
    `AV_AUTH_USERS` (which requires `docker compose` shell access to the host running the
    stack to create/rotate/revoke, cmd_auth.py). Only `token_hash` (sha256) is ever
    stored; the plaintext token is shown exactly once, at creation (`av token create`),
    exactly like `av registry keygen`'s private key never round-trips back out."""
    __tablename__ = "api_tokens"

    id = Column(String, primary_key=True, default=_new_uuid)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=True)  # null = service token
    name = Column(String, nullable=False)
    token_hash = Column(String, nullable=False, unique=True, index=True)
    prefix = Column(String, nullable=False)  # first 8 chars, for display in `av token list`
    scopes = Column(JSON, nullable=True)  # explicit scopes; null = role-derived only
    expires_at = Column(DateTime, nullable=True)
    last_used_at = Column(DateTime, nullable=True)
    revoked_at = Column(DateTime, nullable=True)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)


class DBSsoProvider(Base):
    """An OIDC or SAML identity provider configured for a tenant. `config` holds the
    provider-specific JSON; any client secret inside it is Fernet-encrypted at rest under
    `AV_SECRET_KEY` (`sso_crypto.py`) -- creation is refused when that key is unset."""
    __tablename__ = "sso_providers"

    id = Column(String, primary_key=True, default=_new_uuid)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    kind = Column(String, nullable=False)  # oidc | saml
    name = Column(String, nullable=False)
    config = Column(JSON, nullable=False)
    enabled = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=utcnow_naive)


class DBSession(Base):
    """A logged-in session (`av login`, or the webui's browser flow) — distinct from
    `api_tokens`: a session comes from an interactive SSO login and carries a shorter,
    refreshable lifetime; a token is a long-lived credential minted directly. Only hashes
    are stored, matching `api_tokens`."""
    __tablename__ = "sessions"

    id = Column(String, primary_key=True, default=_new_uuid)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    token_hash = Column(String, nullable=False, unique=True, index=True)
    refresh_hash = Column(String, nullable=True, unique=True, index=True)
    account_id = Column(String, nullable=True, index=True)
    family = Column(String, nullable=True, index=True)  # one sign-in on one device, across refreshes
    issued_at = Column(DateTime, default=utcnow_naive)
    expires_at = Column(DateTime, nullable=False)
    revoked_at = Column(DateTime, nullable=True)
    ip = Column(String, nullable=True)
    user_agent = Column(String, nullable=True)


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


class DBWorkspaceInvite(Base):
    __tablename__ = "workspace_invites"

    id = _key()
    tenant_id = _tenant()
    email = Column(String, nullable=True)  # none for a join code
    code_hash = Column(String, nullable=False, unique=True)
    role = Column(String, nullable=False, default="maintainer")
    max_uses = Column(Integer, nullable=False, default=1)
    uses = Column(Integer, nullable=False, default=0, server_default="0")
    expires_at = Column(DateTime, nullable=False)
    created_by = Column(String, nullable=False)
    created_at = _created()
    revoked_at = Column(DateTime, nullable=True)


class DBSubscription(Base):
    __tablename__ = "subscriptions"

    id = _key()
    tenant_id = _tenant()
    provider = Column(String, nullable=False)
    provider_customer_id = Column(String, nullable=True)
    provider_subscription_id = Column(String, nullable=True, unique=True)
    plan = Column(String, nullable=False)
    status = Column(String, nullable=False, default="pending")
    users = Column(Integer, nullable=False, default=1)
    max_users = Column(Integer, nullable=True)  # how far SCIM may grow without asking
    price = Column(JSON, nullable=False)  # the plan figures this customer pays
    discount_percent = Column(Integer, nullable=False, default=0, server_default="0")
    company = Column(JSON, nullable=True)
    country = Column(String, nullable=True)
    storage_cap_cents = Column(Integer, nullable=True)  # none = no extra storage agreed
    period_start = Column(DateTime, nullable=True)
    period_end = Column(DateTime, nullable=True)
    ends_at = Column(DateTime, nullable=True)
    failed_at = Column(DateTime, nullable=True)
    last_event_at = Column(DateTime, nullable=True)
    created_at = _created()
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)


class DBLicense(Base):
    __tablename__ = "licenses"

    id = _key()
    tenant_id = _tenant()
    license_id = Column(String, nullable=False)
    firm = Column(String, nullable=False)
    plan = Column(String, nullable=False)
    users = Column(Integer, nullable=True)
    key_text = Column(Text, nullable=False)
    starts_at = Column(DateTime, nullable=False)
    ends_at = Column(DateTime, nullable=False)
    created_at = _created()
    revoked_at = Column(DateTime, nullable=True)

    __table_args__ = (Index("ix_licenses_tenant_license", "tenant_id", "license_id", unique=True),)


class DBSupportTicket(Base):
    __tablename__ = "support_tickets"

    id = _key()
    tenant_id = _tenant()
    created_by = Column(String, nullable=False)
    subject = Column(String, nullable=False)
    plan = Column(String, nullable=False)
    status = Column(String, nullable=False, default="open")
    created_at = _created()
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)
    due_at = Column(DateTime, nullable=True)
    closed_at = Column(DateTime, nullable=True)


class DBSupportMessage(Base):
    __tablename__ = "support_messages"

    id = _key()
    tenant_id = _tenant()
    ticket_id = Column(String, ForeignKey("support_tickets.id"), nullable=False, index=True)
    author = Column(String, nullable=False)
    from_staff = Column(Boolean, nullable=False, default=False, server_default="false")
    body = Column(Text, nullable=False)
    attachment = Column(JSON, nullable=True)
    created_at = _created()


class DBSupportGrant(Base):
    """A customer's time-limited permission for staff to read workspace content."""
    __tablename__ = "support_grants"

    id = _key()
    tenant_id = _tenant()
    granted_by = Column(String, nullable=False)
    created_at = _created()
    expires_at = Column(DateTime, nullable=False)
    revoked_at = Column(DateTime, nullable=True)


class DBTenantUsage(Base):
    __tablename__ = "tenant_usage"

    tenant_id = Column(String, ForeignKey("tenants.id"), primary_key=True)
    bytes = Column(BigInteger, nullable=False, default=0, server_default="0")
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)


class DBUsageDaily(Base):
    __tablename__ = "usage_daily"

    tenant_id = Column(String, ForeignKey("tenants.id"), primary_key=True)
    day = Column(Date, primary_key=True)
    bytes = Column(BigInteger, nullable=False)


class DBDiscount(Base):
    __tablename__ = "discounts"

    id = _key()
    tenant_id = _tenant()
    program = Column(String, nullable=False)
    percent = Column(Integer, nullable=False)
    starts_at = _created()
    ends_at = Column(DateTime, nullable=True)
    approved_by = Column(String, nullable=True)
