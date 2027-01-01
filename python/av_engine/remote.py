"""One way to talk to the registry: the repository's address and sign-in, the reachability check, and the rule that turns
an answer into an error code. Queueing while offline is `av_engine.pending`'s job and is not done here."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from av_core.errors import AVError
from av_engine.refusals import AuthenticationError
from av_engine.repo import resolve_remote

if TYPE_CHECKING:
    from av_engine.client import VaultClient

__all__ = ["registry", "require_online", "send", "call", "look"]


def registry(repo_root: Path) -> VaultClient:
    from av_engine.client import VaultClient  # pulls in `requests`: only when a command talks to the registry

    return VaultClient(*resolve_remote(repo_root))


def require_online(repo_root: Path, why: str) -> VaultClient:
    """The client of a command that cannot work offline; `why` says so in the refusal."""
    client = registry(repo_root)
    if not client.server_available():
        raise AVError("unreachable_queued", f"Registry unreachable at {client.server_url} — {why}")
    return client


def _rejected() -> AuthenticationError:
    return AuthenticationError("Server rejected the request (401) — this registry is protected and needs a valid "
                               "access token.")


def send(client: Any, method: str, path: str, *, json: Any = None, params: dict | None = None,
         timeout: float | None = None, **extra: Any) -> Any:
    """The response itself, for the few callers that judge the status themselves. Every request has a time limit."""
    extra.update({name: value for name, value in (("json", json), ("params", params)) if value is not None})
    timeout = timeout or getattr(client, "_timeout", None)
    if timeout:
        extra["timeout"] = timeout
    return getattr(client.session, method.lower())(f"{client.server_url}{path}", **extra)


def _ask(client: Any, method: str, path: str, json: Any, params: dict | None, offline: str | None) -> Any:
    try:
        return send(client, method, path, json=json, params=params)
    except Exception as exc:
        if offline is None or getattr(exc, "av_code", None):
            raise
        raise AVError("unreachable_queued", offline) from exc


def call(client: Any, method: str, path: str, *, json: Any = None, params: dict | None = None,
         ok: tuple[int, ...] = (200, 201), failed: str = "The registry refused the request",
         errors: dict[int, tuple[str, str | None]] | None = None, offline: str | None = None) -> Any:
    """The JSON answer. Another status raises: `errors[status]` as (code, message), where no message means the server's
    own `detail`; else `validation` after `failed`.

    `offline` is the refusal for a request that got no answer; without it the network error goes up unchanged."""
    resp = _ask(client, method, path, json, params, offline)
    if resp.status_code in ok:
        return resp.json()
    if errors and resp.status_code in errors:
        code, message = errors[resp.status_code]
        raise AVError(code, message if message is not None else str(resp.json().get("detail", resp.text[:300])))
    if resp.status_code == 401:
        raise _rejected()
    raise AVError("validation", f"{failed}: HTTP {resp.status_code} {resp.text[:200]}")


def look(client: Any, path: str, *, params: dict | None = None, offline: str | None = None) -> Any:
    """A lookup that may come back empty: the JSON of a 200, else None. A rejected token is not an empty answer."""
    resp = _ask(client, "get", path, None, params, offline)
    if resp.status_code == 401:
        raise _rejected()
    return resp.json() if resp.status_code == 200 else None
