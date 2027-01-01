"""What each accounts operation takes."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Nothing:
    pass


# --- the accounts on this computer ---------------------------------------

@dataclass(frozen=True)
class OneName:
    name: str


@dataclass(frozen=True)
class MaybeName:
    name: str | None = None


@dataclass(frozen=True)
class AddAccount:
    url: str
    name: str | None = None
    login_name: str | None = None
    password: str | None = field(default=None, repr=False)
    totp: str | None = field(default=None, repr=False)
    token: str | None = None
    open_browser: bool = True


@dataclass(frozen=True)
class UseAccount:
    name: str
    here: bool = False


@dataclass(frozen=True)
class Unlock:
    name: str | None
    pin: str = field(repr=False)


@dataclass(frozen=True)
class SetPin:
    name: str
    pin: str = field(repr=False)
    old: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class StaySignedIn:
    name: str
    stay: bool
    pin: str = field(repr=False)


# --- plan, payment, trial and cloud copy -----------------------------------

@dataclass(frozen=True)
class ForAccount:
    account: str | None = None


@dataclass(frozen=True)
class Upgrade:
    plan: str
    account: str | None = None
    users: int | None = None
    country: str | None = None
    company: str | None = None
    vat_id: str | None = None
    private: bool = False
    accept_withdrawal: bool = False
    referral: str | None = None


@dataclass(frozen=True)
class SetSeats:
    users: int
    account: str | None = None
    max_users: int | None = None
    confirm_cost: bool = False


@dataclass(frozen=True)
class StorageLimit:
    amount: str
    account: str | None = None


@dataclass(frozen=True)
class Program:
    name: str
    note: str = ""
    account: str | None = None


# --- license keys ----------------------------------------------------------

@dataclass(frozen=True)
class InstallLicense:
    key: str = field(repr=False)
    local_only: bool = False
    use_server: bool = False


@dataclass(frozen=True)
class RemoveLicense:
    use_server: bool = False


@dataclass(frozen=True)
class IssueLicense:
    firm: str
    plan: str = "team"
    users: int = 5
    days: int = 365
    device: str | None = None
    trial: bool = False


@dataclass(frozen=True)
class OneLicense:
    license_id: str


# --- the owner -------------------------------------------------------------

@dataclass(frozen=True)
class OwnerInit:
    email: str
    key: str = field(repr=False)
    container: str | None
    key_file: str | None = None


@dataclass(frozen=True)
class OwnerLogin:
    email: str
    url: str | None = None
    key_file: str | None = None
    key: str | None = field(default=None, repr=False)
    totp: str | None = field(default=None, repr=False)
    code: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class ResetOwnerKey:
    email: str
    key: str = field(repr=False)
    url: str | None = None
    local_only: bool = False
    wait_approval: bool = False
    container: str | None = None
    key_file: str | None = None


@dataclass(frozen=True)
class GrantRole:
    email: str
    role: str


@dataclass(frozen=True)
class OneEmail:
    email: str


@dataclass(frozen=True)
class LaunchCheck:
    legal_reviewed: bool = False
    vat_reviewed: bool = False
    license_key_backed_up: bool = False
    legal_gaps: tuple[str, ...] = ()


@dataclass(frozen=True)
class PriceList:
    server: bool = False


@dataclass(frozen=True)
class PriceChange:
    """`request` is the server's own form: {"set": target, "values": {...}} or {"adjust": [plans], "by": ..., "exact": ...}."""

    request: dict
    server: bool = False


# --- support ---------------------------------------------------------------

@dataclass(frozen=True)
class NewTicket:
    subject: str
    body: str
    attachment: dict | None = None


@dataclass(frozen=True)
class OneTicket:
    ticket_id: str


@dataclass(frozen=True)
class TicketReply:
    ticket_id: str
    body: str


@dataclass(frozen=True)
class SupportGrant:
    hours: int


@dataclass(frozen=True)
class SupportBundle:
    output_dir: str | None = None
    migration_id: str | None = None


# --- signing in ------------------------------------------------------------

@dataclass(frozen=True)
class Login:
    url: str | None = None
    provider_id: str | None = None
    open_browser: bool = True


# --- protected mode --------------------------------------------------------

@dataclass(frozen=True)
class SetToken:
    token: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class RotateToken:
    username: str | None = None


@dataclass(frozen=True)
class AddTokenUser:
    name: str
    token: str | None = field(default=None, repr=False)
    expires_in_days: int | None = None
    scopes: tuple[str, ...] = ()


# --- tokens, users, roles, workspaces, sign-in providers --------------------

@dataclass(frozen=True)
class CreateToken:
    name: str
    scopes: tuple[str, ...] = ()
    expires_in_days: int | None = None
    no_expiry: bool = False


@dataclass(frozen=True)
class OneId:
    id: str


@dataclass(frozen=True)
class CreateUser:
    username: str
    email: str | None = None
    display_name: str | None = None


@dataclass(frozen=True)
class RoleGrant:
    subject_type: str
    subject_id: str
    role_id: str
    project_id: str | None = None


@dataclass(frozen=True)
class Bindings:
    subject_id: str | None = None


@dataclass(frozen=True)
class CreateRole:
    name: str
    scopes: tuple[str, ...]
    description: str | None = None


@dataclass(frozen=True)
class CreateTenant:
    slug: str
    name: str


@dataclass(frozen=True)
class OneTenant:
    ref: str | None = None


@dataclass(frozen=True)
class ListTenants:
    status: str | None = None


@dataclass(frozen=True)
class UpdateTenant:
    ref: str
    name: str | None = None
    settings_json: str | None = None


@dataclass(frozen=True)
class SetEntitlements:
    ref: str
    plan: str | None = None
    seats: int | None = None
    features: tuple[str, ...] = ()
    clear: bool = False


@dataclass(frozen=True)
class AddProvider:
    name: str
    kind: str
    issuer: str | None = None
    client_id: str | None = None
    client_secret: str | None = field(default=None, repr=False)
    metadata_url: str | None = None
    metadata_file: str | None = None
    jit_provisioning: bool = False
    claims_email: str = "email"
    claims_name: str = "name"
    claims_groups: str = "groups"
    group_roles: tuple[str, ...] = ()
    config_json: str | None = None
    disabled: bool = False
