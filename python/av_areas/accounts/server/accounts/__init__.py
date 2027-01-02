"""Accounts: sign-up, sign-in, sessions, two-step codes, workspaces and invitations (`/api/account/*`).

The cloud edition always serves these routes. A self-hosted server serves them only with `AV_ACCOUNTS=1`, so an
upgraded server never lets a stranger sign up as its first owner.

`base` holds what the routes share, so a test replaces a helper there."""
from av_server import (  # noqa: F401 - the names 1.16 offers here
    authz, device_flow, edition, entitlements, holds, identity, mailer, oauth_login, rate_limit, sso_crypto,
)
from av_server.redis_cache import (  # noqa: F401 - the names 1.16 offers here
    cache,
)
from .base import (  # noqa: F401 - the names 1.16 offers here
    _add_session, _audit, _body, _email, _EMAIL, _end_sessions, _fail, _issue_token, _link, _locale,
    _login_limiter, _new_password, _plan_settings, _require_enabled, _ROLE_IDS, _take_token, _text, _throttle,
    _token_response, _USERNAME, _username_for, ACCESS_TTL, add_member, current, DELETION_DELAY, enabled,
    ensure_workspace, INVITE_TTL, memberships, platform_db, public_url, REFRESH_COOKIE, REFRESH_TTL,
    require_verified, router, sign_in, STATE_COOKIE, system_db, TOKEN_TTL,
)
from .registration import (  # noqa: F401 - the names 1.16 offers here
    _change_email, _first_owner_allowed, _FORMS, _HEADERS, _invite_for, _join_by_form, _PAGE, _page, _reset,
    _verify, confirm, confirm_page, options, password_forgot, password_reset, signup, verify_email,
)
from .signin import (  # noqa: F401 - the names 1.16 offers here
    _check_totp, email_change, end_session, login, logout, me, refresh, sessions, switch_workspace,
    totp_disable, totp_enable, totp_setup, workspaces,
)
from .teams import (  # noqa: F401 - the names 1.16 offers here
    _account_for_identity, _may_manage_users, _provider, _redirect_uri, create_invite, device_approve,
    device_code, DEVICE_INTERVAL, device_token, DEVICE_TTL, join, list_invites, oauth_callback, oauth_exchange,
    oauth_start, revoke_invite, sso_options,
)
from .data import (  # noqa: F401 - the names 1.16 offers here
    _sole_owned, export, purge_due_accounts, request_deletion,
)
