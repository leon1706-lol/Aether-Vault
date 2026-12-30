"""Authorization decisions as pure functions over plain data.

`server.py` and `identity.py` call these; they hold no I/O, so every rule is checkable on
its own (tests/test_authz.py, the Lean `Authorize` spec). The decisions:

* a route that needs scope S is open to a caller whose scopes hold `*` or S;
* a role's permissions are the union of its bindings, a token's own scope list only narrows;
* a custom role can never carry a scope its creator lacks, and built-ins are immutable;
* a project owned by another tenant is refused (write: 403, read: 404);
* a suspended tenant's callers are refused everywhere.
"""
from __future__ import annotations

from collections.abc import Iterable

WILDCARD = "*"

#: Every scope `require_scope()` knows, plus `read`/`scim`, which roles carry.
KNOWN_SCOPES = frozenset({
    "admin", "eval:write", "improver:write", "policy:write", "review", "scorer",
    "token:write", "user:write", "scim", "read", "migration:write", "hold:manage",
})

BUILTIN_ROLE_NAMES = frozenset({"owner", "admin", "maintainer", "trainer", "reviewer", "reader"})

WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def has_scope(scopes: Iterable[str] | None, required: str) -> bool:
    """True when `scopes` (None or empty means unrestricted, as for anonymous mode) allows `required`."""
    held = list(scopes or [WILDCARD])
    return WILDCARD in held or required in held


def effective_scopes(role_scopes: Iterable[str], token_scopes: Iterable[str] | None) -> list[str]:
    """A token with an explicit scope list is narrowed to the roles' scopes; without one it
    carries exactly the roles' scopes."""
    roles = set(role_scopes)
    return sorted(set(token_scopes) & roles) if token_scopes else sorted(roles)


def union_permissions(permission_lists: Iterable[Iterable[str] | None]) -> list[str]:
    merged: set[str] = set()
    for permissions in permission_lists:
        merged.update(permissions or [])
    return sorted(merged)


def unknown_scopes(permissions: Iterable[str]) -> list[str]:
    """Permissions that are not in the scope vocabulary (the wildcard is not grantable by a custom role)."""
    return sorted(p for p in set(permissions) if p not in KNOWN_SCOPES)


def can_grant(creator_scopes: Iterable[str] | None, permissions: Iterable[str]) -> bool:
    """A creator may only hand out scopes it holds itself; `*` holds everything."""
    held = set(creator_scopes or [WILDCARD])
    return WILDCARD in held or set(permissions) <= held


def is_read_only(granted: Iterable[str] | None, token_scopes: Iterable[str] | None, strict: bool = False) -> bool:
    """True when only `read` is held, by roles or by the token's own list. A caller with no role at all is
    read-only only when `strict` (cloud); self-hosted tokens minted without roles keep writing."""
    if token_scopes and set(token_scopes) == {"read"}:
        return True
    held = set(granted or [])
    return held == {"read"} if held else strict


def role_name_allowed(name: str, builtin_names: Iterable[str] = BUILTIN_ROLE_NAMES) -> bool:
    """Custom roles may not reuse a built-in name (built-ins are immutable)."""
    return bool(name) and name.strip().lower() not in {b.lower() for b in builtin_names}


def project_decision(caller_tenant: str | None, project_tenant: str | None, method: str) -> str:
    """"allow", "deny" (403, writes) or "not_found" (404, reads) for a project owned by `project_tenant`."""
    if caller_tenant is None or project_tenant is None or caller_tenant == project_tenant:
        return "allow"
    return "deny" if method.upper() in WRITE_METHODS else "not_found"


def tenant_active(status: str | None) -> bool:
    return (status or "active") == "active"


def tenant_decision(caller_tenant: str | None, tenant_status: str | None) -> str:
    """"allow" or "suspended" for a caller whose tenant has `tenant_status`."""
    if caller_tenant is None:
        return "allow"
    return "allow" if tenant_active(tenant_status) else "suspended"


def last_admin_blocks_delete(user_is_admin: bool, other_active_admins: int) -> bool:
    """Deleting the last admin of a tenant would lock it out."""
    return user_is_admin and other_active_admins == 0
