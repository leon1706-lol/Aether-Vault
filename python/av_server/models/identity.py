"""Workspaces, projects, users, groups, roles, tokens, sign-in providers and sessions."""
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, JSON, String

from av_server.tablebase import Base, _new_uuid, utcnow_naive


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


class DBProject(Base):
    """The tenant that owns a `project_id`. Was purely virtual before v1.3.2 — `av init`
    mints `project_id` client-side and no server-side row ever existed for it (`GET
    /api/projects` was a `GROUP BY DBCommit.project_id`, see routes/repository.py::list_projects).
    `id` reuses the existing free-text project_id string verbatim — no rename anywhere
    else in the schema. First writer for an unseen project_id claims it for their tenant
    (`_enforce_project_tenant()`, server.py) — this table is lazily populated, not
    pre-provisioned, matching `av init`'s zero-ceremony flow."""
    __tablename__ = "projects"

    id = Column(String, primary_key=True)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)
    archived_at = Column(DateTime, nullable=True)
    deleted_at = Column(DateTime, nullable=True)  # in the trash until purged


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
