"""Shared HTTP helper for the remote-administration commands (tenant/user/role)."""
from __future__ import annotations

from .core import fail, resolve_remote


def call(repo_root, command: str, method: str, path: str, *, json_body=None, params=None, missing: str = "Not found."):
    """One admin request: returns the JSON body, or exits through `fail` with the documented code."""
    from av_engine.client import VaultClient

    client = VaultClient(*resolve_remote(repo_root))
    try:
        resp = client.session.request(method, f"{client.server_url}{path}", json=json_body, params=params)
    except Exception as exc:
        refused = getattr(exc, "av_code", None)
        if refused:
            fail(None, refused, str(exc), command=command)
        fail(None, "unreachable_queued", "Registry unreachable — nothing changed.", command=command)
    if resp.status_code == 403:
        detail = ""
        try:
            detail = str(resp.json().get("detail", ""))
        except ValueError:
            pass
        if "policy_denied" in detail:
            reason = resp.json()["detail"]
            fail(None, "policy_denied", f"Refused: {reason['reason'] if isinstance(reason, dict) else reason}.",
                 command=command)
        if "plan_required" in detail:
            fail(None, "plan_required", "The workspace is read-only or its plan has no room (see `av billing status`).",
                 command=command)
        if "tenant_denied" in detail:
            fail(None, "tenant_denied", "The tenant is suspended or not yours.", command=command)
        if "entitlement_denied" in detail:
            fail(None, "scope_denied", f"The tenant's plan does not allow this ({detail}).", command=command)
        fail(None, "scope_denied", f"Your token lacks the required scope ({detail or 'forbidden'}).", command=command)
    if resp.status_code == 404:
        fail(None, "validation", missing, command=command)
    if resp.status_code >= 400:
        fail(None, "validation", f"{command} failed: HTTP {resp.status_code} {resp.text[:200]}", command=command)
    return resp.json()
