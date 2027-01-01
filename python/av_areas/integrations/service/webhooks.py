"""The registry's signed event subscriptions and their delivery ledger."""
from __future__ import annotations

from typing import Any

from av_core.errors import AVError
from av_engine import remote
from av_engine.callsite import repository

from .. import contracts


def _ask(context, method: str, path: str, *, json: Any = None, params: dict | None = None) -> Any:
    client = remote.registry(repository(context))
    try:
        return client.session.request(method, f"{client.server_url}{path}", json=json, params=params, timeout=30)
    except Exception as exc:
        if getattr(exc, "av_code", None):
            raise
        raise AVError("unreachable_queued", f"Registry unreachable: {exc}") from exc


def _rows(context) -> list:
    resp = _ask(context, "GET", "/api/webhooks")
    return resp.json().get("webhooks", []) if resp.status_code == 200 else []


def _missing(resp, webhook_id: str) -> None:
    if resp.status_code == 404:
        raise AVError("validation", f"No such webhook: {webhook_id}")


def add(request: contracts.AddWebhook, context) -> dict:
    resp = _ask(context, "POST", "/api/webhooks", json={
        "url": request.url, "secret": request.secret, "project_id": request.project_id,
        "kinds": list(request.kinds) or None})
    if resp.status_code == 422:
        raise AVError("validation", resp.json().get("detail", "invalid payload"))
    if resp.status_code != 200:
        raise AVError("validation", f"registry rejected webhook ({resp.status_code})")
    return resp.json()


def listing(request: contracts.Nothing, context) -> dict:
    return {"webhooks": _rows(context)}


def remove(request: contracts.OneWebhook, context) -> dict:
    _missing(_ask(context, "DELETE", f"/api/webhooks/{request.webhook_id}"), request.webhook_id)
    return {"deleted": request.webhook_id}


def ping(request: contracts.OneWebhook, context) -> dict:
    _missing(_ask(context, "POST", f"/api/webhooks/{request.webhook_id}/test"), request.webhook_id)
    return {"delivered": True}


def enable(request: contracts.OneWebhook, context) -> dict:
    _missing(_ask(context, "POST", f"/api/webhooks/{request.webhook_id}/enable"), request.webhook_id)
    return {"enabled": request.webhook_id}


def show(request: contracts.OneWebhook, context) -> dict:
    wanted = request.webhook_id
    row = next((w for w in _rows(context) if w["id"] == wanted or w["id"].startswith(wanted)), None)
    if row is None:
        raise AVError("validation", f"No such webhook: {wanted}")
    resp = _ask(context, "GET", "/api/admin/webhook-deliveries", params={"webhook_id": row["id"], "limit": 5})
    recent = resp.json().get("deliveries", []) if resp.status_code == 200 else []
    return {"webhook": row, "recent_deliveries": recent}


def deliveries(request: contracts.Deliveries, context) -> dict:
    params: dict = {"limit": request.limit}
    for name in ("webhook_id", "status", "event_kind", "since", "until", "cursor"):
        if getattr(request, name):
            params[name] = getattr(request, name)
    resp = _ask(context, "GET", "/api/admin/webhook-deliveries", params=params)
    return resp.json() if resp.status_code == 200 else {}


def purge(request: contracts.PurgeDeliveries, context) -> dict:
    """`context.extra["confirm"]()`, when given, ends the call to refuse."""
    confirm = context.extra.get("confirm")
    if confirm:
        confirm()
    params = {"status": request.status, **({"webhook_id": request.webhook_id} if request.webhook_id else {})}
    return _ask(context, "DELETE", "/api/admin/webhook-deliveries", params=params).json()


def replay(request: contracts.OneDelivery, context) -> dict:
    resp = _ask(context, "POST", f"/api/admin/webhook-deliveries/{request.delivery_id}/replay")
    if resp.status_code == 404:
        raise AVError("validation", f"No such delivery: {request.delivery_id}")
    if resp.status_code == 409:
        raise AVError("validation", resp.json().get("detail", "delivery cannot be replayed"))
    return resp.json()
