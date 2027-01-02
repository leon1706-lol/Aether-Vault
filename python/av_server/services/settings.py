"""Part of the registry server: settings."""


import functools
import logging
import os


logger = logging.getLogger("av_server")

# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------

# Webhook delivery retry worker: failed deliveries persist with a next_retry_at and are
# re-driven on an interval until AV_WEBHOOK_MAX_ATTEMPTS is exhausted → dead-letter.
WEBHOOK_MAX_ATTEMPTS = int(os.environ.get("AV_WEBHOOK_MAX_ATTEMPTS", "5"))
WEBHOOK_RETRY_INTERVAL_SECS = int(os.environ.get("AV_WEBHOOK_RETRY_INTERVAL_SECS", "30"))
# Exponential backoff cap and per-webhook auto-disable threshold.
WEBHOOK_RETRY_MAX_SECS = int(os.environ.get("AV_WEBHOOK_RETRY_MAX_SECS", "3600"))
# 0 = off (default): a webhook never auto-disables regardless of consecutive failures.
WEBHOOK_DISABLE_AFTER = int(os.environ.get("AV_WEBHOOK_DISABLE_AFTER", "20"))

# A new DB token expires after this many days unless the caller passes `expires_in_days` or `no_expiry: true`.
# 0 restores the pre-v1.10.0 behavior (never expires).
TOKEN_DEFAULT_TTL_DAYS = int(os.environ.get("AV_TOKEN_DEFAULT_TTL_DAYS", "90"))
# Terminal-status (delivered/dead) delivery rows are swept with the event retention window.
AUDIT_RETENTION_DAYS = int(os.environ.get("AV_AUDIT_RETENTION_DAYS", "90"))


@functools.lru_cache(maxsize=1)
def _installed_version() -> str:
    """The real installed package version, from ONE source (importlib.metadata) instead
    of a hardcoded literal that could drift from the actual release. Deliberately NOT
    importing av_cli here -- the server package has never depended on it.

    V1.6.0 (Probleme.md): this ran `importlib.metadata.version()` -- a real filesystem
    scan of installed-package metadata -- on EVERY `/api/health` call, and every client
    (`VaultClient.server_available()`) probes health before every upload. The installed
    version cannot change without restarting this process (a new deploy IS a new process),
    so caching for the process's lifetime is exact, not an approximation -- unlike the
    Bloom Filter's fail-open caching, there is no staleness case to worry about here."""
    try:
        from importlib.metadata import version as _pkg_version

        return _pkg_version("aether-vault-lite")
    except Exception:
        return "unknown"


# ---------------------------------------------------------------------------
# Garbage Collection
# ---------------------------------------------------------------------------

# Objects newer than this many seconds are never collected, even if no commit references
# them yet -- a client uploads shards before pushing the commit, so GC running inside
# that window would otherwise delete a live, in-flight object. Closes the race without a
# global GC/upload lock.
GC_GRACE_SECONDS = int(os.environ.get("AV_GC_GRACE_SECONDS", "3600"))
