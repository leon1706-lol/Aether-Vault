"""What a workspace owns besides its repository, with row-level security by `tenant_id`."""
from sqlalchemy import BigInteger, Boolean, Column, Date, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint

from av_server.tablebase import Base, _created, _key, _tenant, utcnow_naive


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


class DBComment(Base):
    __tablename__ = "comments"

    id = _key()
    tenant_id = _tenant()
    project_id = Column(String, nullable=False, index=True)
    target_kind = Column(String, nullable=False)  # commit | run | promotion
    target_id = Column(String, nullable=False, index=True)
    author = Column(String, nullable=False)
    body = Column(Text, nullable=False)
    created_at = _created()
    resolved_at = Column(DateTime, nullable=True)
    resolved_by = Column(String, nullable=True)


class DBMention(Base):
    __tablename__ = "mentions"

    id = _key()
    tenant_id = _tenant()
    comment_id = Column(String, ForeignKey("comments.id"), nullable=False, index=True)
    username = Column(String, nullable=False, index=True)
    created_at = _created()
    seen_at = Column(DateTime, nullable=True)


class DBAlertRule(Base):
    __tablename__ = "notification_rules"

    id = _key()
    tenant_id = _tenant()
    project_id = Column(String, nullable=True)
    kind = Column(String, nullable=False)
    config = Column(JSON, nullable=True)
    channel = Column(String, nullable=False)  # email | slack | teams
    target = Column(String, nullable=False)  # encrypted
    enabled = Column(Boolean, nullable=False, default=True, server_default="true")
    created_by = Column(String, nullable=False)
    created_at = _created()
    last_fired_at = Column(DateTime, nullable=True)


class DBStorageBackend(Base):
    __tablename__ = "storage_backends"

    id = _key()
    tenant_id = _tenant()
    kind = Column(String, nullable=False)  # s3 | azure
    config = Column(JSON, nullable=False)  # secrets inside are encrypted
    active = Column(Boolean, nullable=False, default=False, server_default="false")
    created_at = _created()
    verified_at = Column(DateTime, nullable=True)


class DBObjectLocation(Base):
    """Where an object lives when it is not in the default local storage."""
    __tablename__ = "object_locations"

    tenant_id = Column(String, ForeignKey("tenants.id"), primary_key=True)
    hash = Column(String, primary_key=True)
    backend_id = Column(String, ForeignKey("storage_backends.id"), nullable=True)
    tier = Column(String, nullable=False, default="hot", server_default="hot")
    restore_requested_at = Column(DateTime, nullable=True)
    restored_until = Column(DateTime, nullable=True)


class DBTrashItem(Base):
    __tablename__ = "trash"

    id = _key()
    tenant_id = _tenant()
    kind = Column(String, nullable=False)  # project | branch
    name = Column(String, nullable=False)
    payload = Column(JSON, nullable=True)
    deleted_by = Column(String, nullable=False)
    deleted_at = _created()
    purge_at = Column(DateTime, nullable=False, index=True)
    restored_at = Column(DateTime, nullable=True)
    purged_at = Column(DateTime, nullable=True)


class DBPublicPage(Base):
    __tablename__ = "public_pages"

    id = _key()
    tenant_id = _tenant()
    project_id = Column(String, nullable=False)
    slug = Column(String, nullable=False, unique=True)
    created_by = Column(String, nullable=False)
    created_at = _created()
    withdrawn_at = Column(DateTime, nullable=True)
    reports = Column(Integer, nullable=False, default=0, server_default="0")


class DBOrgRules(Base):
    __tablename__ = "org_rules"

    tenant_id = Column(String, ForeignKey("tenants.id"), primary_key=True)
    rules = Column(JSON, nullable=False)
    updated_by = Column(String, nullable=False)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)


class DBWorkloadIssuer(Base):
    """A cluster (or other OIDC issuer) whose service-account tokens may be exchanged."""
    __tablename__ = "workload_issuers"

    id = Column(String, primary_key=True)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    issuer = Column(String, nullable=False)
    audience = Column(String, nullable=False)
    jwks_uri = Column(String, nullable=True)
    jwks = Column(JSON, nullable=True)  # static keys, for a cluster the registry cannot reach
    created_by = Column(String, nullable=False)
    created_at = _created()
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_workload_issuers_name"),)


class DBWorkloadBinding(Base):
    __tablename__ = "workload_bindings"

    id = Column(String, primary_key=True)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    issuer_id = Column(String, ForeignKey("workload_issuers.id", ondelete="CASCADE"), nullable=False)
    namespace = Column(String, nullable=False)
    service_account = Column(String, nullable=False)
    project_id = Column(String, nullable=False)
    limits = Column(JSON, nullable=True)
    created_by = Column(String, nullable=False)
    created_at = _created()
    __table_args__ = (UniqueConstraint("issuer_id", "namespace", "service_account", "project_id", name="uq_workload_binding"),)


class DBWorkloadProfile(Base):
    __tablename__ = "workload_profiles"

    tenant_id = Column(String, ForeignKey("tenants.id"), primary_key=True)
    name = Column(String, primary_key=True)
    project_id = Column(String, nullable=False)
    refs = Column(JSON, nullable=False)
    mode = Column(String, nullable=False)
    limits = Column(JSON, nullable=True)
    created_by = Column(String, nullable=False)
    created_at = _created()


class DBFabricAuthority(Base):
    """A tenant's cache fabric: its certificate authority and the key that signs grants (both encrypted)."""
    __tablename__ = "fabric_authorities"

    tenant_id = Column(String, ForeignKey("tenants.id"), primary_key=True)
    ca_cert = Column(Text, nullable=False)
    ca_key = Column(Text, nullable=False)
    signer = Column(Text, nullable=False)
    signer_public = Column(String, nullable=False)


class DBFabricMember(Base):
    __tablename__ = "fabric_members"

    tenant_id = Column(String, ForeignKey("tenants.id"), primary_key=True)
    name = Column(String, primary_key=True)
    address = Column(String, nullable=False)
    fingerprint = Column(String, nullable=False)
    seen_at = Column(DateTime, nullable=False)
    revoked = Column(Boolean, nullable=False, default=False)
    created_by = Column(String, nullable=False)


class DBWorkloadToken(Base):
    """A read-only credential made from a cluster token; only its hash is kept."""
    __tablename__ = "workload_tokens"

    token_hash = Column(String, primary_key=True)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    binding_id = Column(String, ForeignKey("workload_bindings.id", ondelete="CASCADE"), nullable=False)
    project_id = Column(String, nullable=False)
    subject = Column(String, nullable=False)
    expires_at = Column(DateTime, nullable=False, index=True)
    created_at = _created()
