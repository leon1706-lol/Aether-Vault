"""Which kind of server this is, read from the environment at call time.

`selfhosted` (default) keeps every previous default. `cloud` serves strangers, so it refuses to start without
isolation, real credentials and mail, and turns off anonymous access."""
from __future__ import annotations

import os
from collections.abc import Mapping

SELFHOSTED, CLOUD = "selfhosted", "cloud"


def edition(env: Mapping[str, str] | None = None) -> str:
    value = (env if env is not None else os.environ).get("AV_EDITION", "").strip().lower() or SELFHOSTED
    if value not in (SELFHOSTED, CLOUD):
        raise RuntimeError(f"AV_EDITION must be '{SELFHOSTED}' or '{CLOUD}', got {value!r}")
    return value


def is_cloud(env: Mapping[str, str] | None = None) -> bool:
    return edition(env) == CLOUD


def _flag(name: str, env: Mapping[str, str] | None) -> bool:
    return (env if env is not None else os.environ).get(name, "0") == "1"


def require_auth(env: Mapping[str, str] | None = None) -> bool:
    """Protected mode without a `.env` token: DB tokens and sessions are the only way in."""
    return is_cloud(env) or _flag("AV_REQUIRE_AUTH", env)


def block_private_urls(env: Mapping[str, str] | None = None) -> bool:
    return is_cloud(env) or _flag("AV_BLOCK_PRIVATE_URLS", env)


def missing_cloud_settings(env: Mapping[str, str] | None = None) -> list[str]:
    """What a cloud server still needs; empty for self-hosted servers."""
    env = env if env is not None else os.environ
    if not is_cloud(env):
        return []
    wanted = [("AV_TENANCY_ENFORCE=1", env.get("AV_TENANCY_ENFORCE") == "1"),
              ("AV_CAS_ISOLATION=isolated", env.get("AV_CAS_ISOLATION") == "isolated"),
              ("AV_APP_DATABASE_URL", bool(env.get("AV_APP_DATABASE_URL"))),
              ("AV_SECRET_KEY", bool(env.get("AV_SECRET_KEY"))),
              ("AV_PUBLIC_URL (https://...)", env.get("AV_PUBLIC_URL", "").startswith("https://")),
              ("AV_SMTP_HOST", bool(env.get("AV_SMTP_HOST")))]
    return [name for name, present in wanted if not present]


def tenancy_problems(env: Mapping[str, str] | None = None) -> list[str]:
    """Unsafe tenancy settings. With enforcement on and one shared object store, any tenant that knows an
    object's hash can read it, so the server refuses to start unless the operator accepts that explicitly."""
    env = env if env is not None else os.environ
    if env.get("AV_TENANCY_ENFORCE") != "1":
        return []
    problems = []
    if env.get("AV_CAS_ISOLATION", "shared") != "isolated" and env.get("AV_CAS_SHARED_ACK") != "1":
        problems.append("AV_TENANCY_ENFORCE=1 with AV_CAS_ISOLATION=shared lets one tenant read another's objects by hash: "
                        "set AV_CAS_ISOLATION=isolated, or AV_CAS_SHARED_ACK=1 to accept that")
    if not env.get("AV_APP_DATABASE_URL"):
        problems.append("AV_TENANCY_ENFORCE=1 needs AV_APP_DATABASE_URL, a non-superuser role: the owner role bypasses row-level security")
    return problems


def check_startup(env: Mapping[str, str] | None = None) -> None:
    missing = missing_cloud_settings(env)
    if missing:
        raise RuntimeError("AV_EDITION=cloud needs: " + ", ".join(missing))
    problems = tenancy_problems(env)
    if problems:
        raise RuntimeError("; ".join(problems))
