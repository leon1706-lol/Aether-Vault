"""The project freeze. The registry keeps the state; unfreezing needs the `admin` right, so a client that skips the
check changes nothing."""
from __future__ import annotations

from av_core.errors import AVError
from av_engine import remote
from av_engine.callsite import repository
from av_engine.freeze import project_frozen
from av_engine.repo import load_config

from .. import contracts


def status(request: contracts.Nothing, context) -> dict:
    frozen, reason = project_frozen(repository(context))
    return {"frozen": frozen, "reason": reason}


def set_state(request: contracts.SetFreeze, context) -> dict:
    root = repository(context)
    cfg = load_config(root)
    client = remote.registry(root)
    if not client.server_available():
        raise AVError("unreachable_queued", f"Registry unreachable at {client.server_url} — freeze state is server-"
                                            "authoritative and cannot be set locally-only.")
    resp = remote.send(client, "post", f"/api/freeze/{cfg['project_id']}",
                       json={"frozen": request.frozen, "reason": request.reason})
    if resp.status_code == 403:
        _refuse(resp, cfg["project_id"], request.frozen)
    if resp.status_code != 200:
        raise AVError("validation", f"Registry rejected the freeze request: {resp.text[:200]}")
    return resp.json()


def _refuse(resp, project_id: str, frozen: bool) -> None:
    """A 403 is either another tenant's project or a token without the right; each has its own remedy."""
    try:
        detail = resp.json().get("detail", {})
    except Exception:
        detail = {}
    if not isinstance(detail, dict):
        detail = {}
    if detail.get("error") == "tenant_denied":
        raise AVError("tenant_denied", "This registry's tenant boundary rejected the request — your credential does "
                                       f"not own project '{project_id}'.")
    raise AVError("scope_denied", f"Token lacks the 'admin' scope required to {'freeze' if frozen else 'unfreeze'} "
                                  f"this project ({detail.get('required_scope', 'admin')} required).")
