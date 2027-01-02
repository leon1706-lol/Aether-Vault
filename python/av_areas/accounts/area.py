"""What the accounts area declares. Data only."""
from av_core.area import Area, Command, Operation

from . import contracts

_LATER = "the lifecycle graph is not built yet; it will name the kinds of this operation"


def _reads(verb: str, run: str, takes: type, *more: str) -> Operation:
    return Operation(id=f"accounts.{verb}", run=run, takes=takes, gives=dict, effects=("reads", *more))


def _asks(verb: str, run: str, takes: type) -> Operation:
    return _reads(verb, run, takes, "network")


def _changes(verb: str, run: str, takes: type, *effects: str, **more) -> Operation:
    return Operation(id=f"accounts.{verb}", run=run, takes=takes, gives=dict, effects=effects,
                     no_kinds_reason=_LATER, **more)


def _server(verb: str, run: str, takes: type, *more: str, **rest) -> Operation:
    """Changes something on a registry or the cloud."""
    return _changes(verb, run, takes, "network", "writes_registry", *more, **rest)


def _here(verb: str, run: str, takes: type, *more: str, **rest) -> Operation:
    """Changes something on this computer."""
    return _changes(verb, run, takes, "writes_files", *more, **rest)


N = contracts.Nothing

LIST_ACCOUNTS = _reads("list_accounts", "service.local:listing", N)
CREATE_ACCOUNT = _here("create_account", "service.local:create", contracts.OneName, repeatable=False)
ADD_ACCOUNT = _here("add_account", "service.local:add", contracts.AddAccount, "network")
USE_ACCOUNT = _here("use_account", "service.local:use", contracts.UseAccount)
REMOVE_ACCOUNT = _here("remove_account", "service.local:remove", contracts.OneName, "network", "deletes",
                       repeatable=False)
LOCK_ACCOUNT = _here("lock_account", "service.local:lock", contracts.MaybeName)
UNLOCK_ACCOUNT = _here("unlock_account", "service.local:unlock", contracts.Unlock)
SET_PIN = _here("set_pin", "service.local:set_pin", contracts.SetPin)
STAY_SIGNED_IN = _here("stay_signed_in", "service.local:stay_signed_in", contracts.StaySignedIn)

BILLING_STATUS = _asks("billing_status", "service.billing:status", contracts.ForAccount)
UPGRADE_PLAN = _server("upgrade_plan", "service.billing:upgrade", contracts.Upgrade, repeatable=False, cost="money")
SET_SEATS = _server("set_seats", "service.billing:users", contracts.SetSeats, cost="money")
BILLING_PORTAL = _asks("billing_portal", "service.billing:portal", contracts.ForAccount)
CANCEL_PLAN = _server("cancel_plan", "service.billing:cancel", contracts.ForAccount)
SET_STORAGE_LIMIT = _server("set_storage_limit", "service.billing:storage_limit", contracts.StorageLimit, cost="money")
REFERRAL = _asks("referral", "service.billing:referral", contracts.ForAccount)
APPLY_PROGRAM = _server("apply_program", "service.billing:program", contracts.Program, repeatable=False)
ASK_SERVICE = _server("ask_service", "service.billing:paid_service", contracts.Program, repeatable=False)
START_TRIAL = _server("start_trial", "service.trial:start", contracts.ForAccount, repeatable=False)
TRIAL_STATUS = _asks("trial_status", "service.trial:status", contracts.ForAccount)

CLOUD_ON = _here("cloud_on", "service.cloud:on", contracts.ForAccount, "network")
CLOUD_OFF = _here("cloud_off", "service.cloud:off", N)
CLOUD_STATUS = _reads("cloud_status", "service.cloud:status", N)
CLOUD_SYNC = _server("cloud_sync", "service.cloud:upload", N, "writes_vault")

INSTALL_LICENSE = _here("install_license", "service.license:install", contracts.InstallLicense, "network")
SHOW_LICENSE = _reads("show_license", "service.license:show", N)
REMOVE_LICENSE = _here("remove_license", "service.license:remove", contracts.RemoveLicense, "network", "deletes",
                       repeatable=False)

KEYGEN_LICENSE = _here("keygen_license", "service.owner:keygen", N, repeatable=False)
ISSUE_LICENSE = _here("issue_license", "service.owner:issue", contracts.IssueLicense, repeatable=False)
LIST_LICENSES = _reads("list_licenses", "service.owner:licenses", N)
REVOKE_LICENSE = _server("revoke_license", "service.owner:revoke_license", contracts.OneLicense, "writes_files")
OWNER_INIT = _server("owner_init", "service.owner:init", contracts.OwnerInit, "writes_files", "runs_code")
OWNER_LOGIN = _here("owner_login", "service.owner:login", contracts.OwnerLogin, "network")
RESET_OWNER_KEY = _server("reset_owner_key", "service.owner:reset_key", contracts.ResetOwnerKey, "writes_files",
                          "runs_code", repeatable=False)
GRANT_STAFF = _server("grant_staff", "service.owner:grant", contracts.GrantRole)
REVOKE_STAFF = _server("revoke_staff", "service.owner:revoke_role", contracts.OneEmail)
LAUNCH_CHECK = _asks("launch_check", "service.owner:launch_check", contracts.LaunchCheck)
LIST_STAFF = _asks("list_staff", "service.owner:staff", N)
LIST_PRICES = _asks("list_prices", "service.prices:listing", contracts.PriceList)
PREVIEW_PRICES = _asks("preview_prices", "service.prices:preview", contracts.PriceChange)
APPLY_PRICES = _server("apply_prices", "service.prices:apply", contracts.PriceChange, "writes_files",
                       repeatable=False)
PRICE_HISTORY = _asks("price_history", "service.prices:history", contracts.PriceList)
UNDO_PRICE = _server("undo_price", "service.prices:undo", contracts.PriceList, "writes_files", repeatable=False)

CREATE_TICKET = _server("create_ticket", "service.support:create_ticket", contracts.NewTicket, repeatable=False)
LIST_TICKETS = _asks("list_tickets", "service.support:list_tickets", N)
SHOW_TICKET = _asks("show_ticket", "service.support:show_ticket", contracts.OneTicket)
REPLY_TICKET = _server("reply_ticket", "service.support:reply", contracts.TicketReply, repeatable=False)
CLOSE_TICKET = _server("close_ticket", "service.support:close", contracts.OneTicket)
GRANT_SUPPORT = _server("grant_support", "service.support:grant", contracts.SupportGrant)
REVOKE_SUPPORT = _server("revoke_support", "service.support:revoke", N)
SUPPORT_STATUS = _asks("support_status", "service.support:grant_status", N)
SUPPORT_BUNDLE = _here("support_bundle", "service.support:bundle", contracts.SupportBundle, "network", "runs_code")

LOGIN = _here("login", "service.session:login", contracts.Login, "network")
LOGOUT = _here("logout", "service.session:logout", N)
WHOAMI = _asks("whoami", "service.session:whoami", N)

SET_TOKEN = _here("set_token", "service.protected:set_token", contracts.SetToken, "runs_code", repeatable=False)
CLEAR_TOKEN = _here("clear_token", "service.protected:clear", N, "runs_code")
CHECK_PROTECTION = _asks("check_protection", "service.protected:doctor", N)
ROTATE_TOKEN = _here("rotate_token", "service.protected:rotate", contracts.RotateToken, "runs_code", repeatable=False)
TOKEN_STATE = _reads("token_state", "service.protected:state", N)
ADD_TOKEN_USER = _here("add_token_user", "service.protected:add_user", contracts.AddTokenUser, "runs_code",
                       repeatable=False)
LIST_TOKEN_USERS = _reads("list_token_users", "service.protected:list_users", N)
REMOVE_TOKEN_USER = _here("remove_token_user", "service.protected:remove_user", contracts.OneName, "runs_code",
                          "deletes")

CREATE_TOKEN = _server("create_token", "service.directory:create_token", contracts.CreateToken, repeatable=False)
LIST_TOKENS = _asks("list_tokens", "service.directory:list_tokens", N)
REVOKE_TOKEN = _server("revoke_token", "service.directory:revoke_token", contracts.OneId)
SCIM_STATUS = _asks("scim_status", "service.directory:scim_status", N)
CREATE_SCIM_TOKEN = _server("create_scim_token", "service.directory:create_scim_token", contracts.CreateToken,
                            repeatable=False)
REVOKE_SCIM_TOKEN = _server("revoke_scim_token", "service.directory:revoke_token", contracts.OneId)
CREATE_USER = _server("create_user", "service.directory:create_user", contracts.CreateUser)
LIST_USERS = _asks("list_users", "service.directory:list_users", N)
SUSPEND_USER = _server("suspend_user", "service.directory:suspend_user", contracts.OneId)
SHOW_USER = _asks("show_user", "service.directory:show_user", contracts.OneId)
DELETE_USER = _server("delete_user", "service.directory:delete_user", contracts.OneId, "deletes", repeatable=False)
LIST_ROLES = _asks("list_roles", "service.directory:list_roles", N)
GRANT_ROLE = _server("grant_role", "service.directory:grant_role", contracts.RoleGrant)
LIST_BINDINGS = _asks("list_bindings", "service.directory:list_bindings", contracts.Bindings)
REVOKE_BINDING = _server("revoke_binding", "service.directory:revoke_binding", contracts.OneId)
SHOW_ROLE = _asks("show_role", "service.directory:show_role", contracts.OneId)
CREATE_ROLE = _server("create_role", "service.directory:create_role", contracts.CreateRole)
CREATE_TENANT = _server("create_tenant", "service.directory:create_tenant", contracts.CreateTenant)
SHOW_TENANT = _asks("show_tenant", "service.directory:show_tenant", contracts.OneTenant)
LIST_TENANTS = _asks("list_tenants", "service.directory:list_tenants", contracts.ListTenants)
UPDATE_TENANT = _server("update_tenant", "service.directory:update_tenant", contracts.UpdateTenant)
SUSPEND_TENANT = _server("suspend_tenant", "service.directory:suspend_tenant", contracts.OneTenant)
RESUME_TENANT = _server("resume_tenant", "service.directory:resume_tenant", contracts.OneTenant)
SHOW_ENTITLEMENTS = _asks("show_entitlements", "service.directory:show_entitlements", contracts.OneTenant)
SET_ENTITLEMENTS = _server("set_entitlements", "service.directory:set_entitlements", contracts.SetEntitlements)
ADD_PROVIDER = _server("add_provider", "service.idp:add", contracts.AddProvider, repeatable=False)
LIST_PROVIDERS = _asks("list_providers", "service.idp:listing", N)
SHOW_PROVIDER = _asks("show_provider", "service.idp:show", contracts.OneId)
TEST_PROVIDER = _asks("test_provider", "service.idp:test", contracts.OneId)
REMOVE_PROVIDER = _server("remove_provider", "service.idp:remove", contracts.OneId, "deletes", repeatable=False)


def _command(name: str, attr: str, module: str, edition: str = "", main_only: tuple[str, ...] = ()) -> Command:
    return Command(name, attr, edition=edition, module=f"command.{module}", main_only=main_only)


AREA = Area(
    name="accounts",
    edition="lite",
    needs=("integrations", "system"),  # support bundle: migration diagnostics and speed check; prices are written into docs
    routes="server.routes:router",
    commands=(
        _command("account", "account", "account"),
        _command("add-user", "add_user_alias", "auth", "main"),
        _command("auth", "auth", "auth", main_only=("add-user", "list-users", "remove-user", "rotate")),
        _command("billing", "billing", "billing", main_only=("program", "referral", "service", "users")),
        _command("cloud", "cloud", "cloud"),
        _command("idp", "idp", "idp", "main"),
        _command("license", "license_", "license", "main"),
        _command("list-users", "list_users_alias", "auth", "main"),
        _command("login", "login", "login"),
        _command("logout", "logout", "login"),
        _command("owner", "owner", "price", "main"),  # the price module adds `av owner price`
        _command("remove-user", "remove_user_alias", "auth", "main"),
        _command("role", "role", "role", "main"),
        _command("scim", "scim", "scim", "main"),
        _command("support", "support", "support", "main"),
        _command("support-bundle", "support_bundle", "support", "main"),
        _command("tenant", "tenant", "tenant", "main"),
        _command("token", "token", "token", "main"),
        _command("trial", "trial", "trial"),
        _command("user", "user", "user", "main"),
        _command("whoami", "whoami", "login"),
    ),
    operations=tuple(value for value in list(globals().values()) if isinstance(value, Operation)),
)
