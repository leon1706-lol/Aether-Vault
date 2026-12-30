"""Whether a plugin may be installed and run. Proven in `formal/AetherVaultFormal/PluginTrust.lean`, `StoreIndex.lean`
and `PluginCompat.lean`."""
from __future__ import annotations

from collections.abc import Mapping, Sequence

from av_plugin_sdk.manifest import satisfies


def install_verdict(listed: bool, blocked: bool, allow_unlisted: bool) -> str:
    """"install", "blocked" or "unlisted". A block holds whatever the person asked for."""
    if blocked:
        return "blocked"
    if not listed and not allow_unlisted:
        return "unlisted"
    return "install"


def host_allowed(declared: Sequence[str], host: str) -> bool:
    """Whether a plugin may be given a connection to `host`: a declared name, `*.domain` for what is below it, or `*`
    for any host."""
    return any(entry in ("*", host) or (entry.startswith("*.") and host.endswith(entry[1:])) for entry in declared)


def index_verdict(serial: int, seen: int, expires: int, now: int) -> str:
    """"ok", "older" (never go back) or "expired"."""
    if serial < seen:
        return "older"
    if now >= expires:
        return "expired"
    return "ok"


def unmet(needs: Mapping[str, str], have: Mapping[str, str]) -> list[str]:
    """The names whose version range what is here does not satisfy; something needed and absent is unmet."""
    return sorted(name for name, spec in needs.items() if name not in have or not satisfies(have[name], spec))
