"""Stand-ins for both providers' APIs, so the whole flow runs without an account and without network access.
Set `base.transport = fake.transport(state)`; `signed()` produces notifications the real adapters accept."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
import urllib.parse
import uuid

from av_integrations.core import vendor


class State:
    def __init__(self):
        self.calls: list[tuple[str, str, dict]] = []
        self.prices: dict[str, dict] = {}
        self.subscriptions: dict[str, list[tuple[str, int]]] = {}
        self.charge_customers: dict[str, str] = {}
        self.fail = False


PADDLE_HOSTS = frozenset({"api.paddle.com", "sandbox-api.paddle.com"})


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def transport(state: State) -> vendor.MockTransport:
    def handle(request: vendor.Request) -> vendor.Response:
        path, host = request.url.path, request.url.host
        raw = request.content.decode() if request.content else ""
        paddle = host in PADDLE_HOSTS
        data = json.loads(raw) if paddle and raw else dict(urllib.parse.parse_qsl(raw))
        state.calls.append((request.method, path, data))
        if state.fail:
            return vendor.Response(500, json={"error": "boom"})
        return _paddle(state, request.method, path, data) if paddle else _stripe(state, request.method, path, data)

    return vendor.MockTransport(handle)


def _stripe(state: State, method: str, path: str, data: dict) -> vendor.Response:
    if path == "/v1/prices":
        price = _id("price")
        state.prices[price] = {"cents": int(data["unit_amount"])}
        return vendor.Response(200, json={"id": price})
    if path == "/v1/coupons":
        return vendor.Response(200, json={"id": _id("coupon")})
    if path == "/v1/checkout/sessions":
        return vendor.Response(200, json={"id": _id("cs"), "url": "https://checkout.stripe.com/c/fake"})
    if path == "/v1/billing_portal/sessions":
        return vendor.Response(200, json={"url": "https://billing.stripe.com/p/fake"})
    if path.startswith("/v1/subscriptions/"):
        items = state.subscriptions.get(path.rsplit("/", 1)[1], [])
        return vendor.Response(200, json={"items": {"data": [
            {"id": f"si_{price}", "price": {"id": price}, "quantity": n} for price, n in items]}})
    if path.startswith("/v1/charges/"):
        return vendor.Response(200, json={"customer": state.charge_customers.get(path.rsplit("/", 1)[1])})
    return vendor.Response(200, json={"id": _id("ii")})


def _paddle(state: State, method: str, path: str, data: dict) -> vendor.Response:
    if path == "/prices":
        price = _id("pri")
        state.prices[price] = {"cents": int(data["unit_price"]["amount"])}
        body = {"id": price}
    elif path == "/discounts":
        body = {"id": _id("dsc")}
    elif path == "/transactions":
        body = {"checkout": {"url": "https://pay.example/?_ptxn=txn_fake"}}
    elif path.endswith("/portal-sessions"):
        body = {"urls": {"general": {"overview": "https://customer-portal.paddle.com/fake"}}}
    else:
        body = {"id": path.split("/")[2]}
    return vendor.Response(200, json={"data": body})


def signed(provider: str, payload: dict, secret: str, now: float | None = None) -> tuple[bytes, dict]:
    """(body, headers) of a notification as the provider would sign it."""
    body = json.dumps(payload).encode()
    stamp = str(int(time.time() if now is None else now))
    if provider == "stripe":
        mac = hmac.new(secret.encode(), stamp.encode() + b"." + body, hashlib.sha256).hexdigest()
        return body, {"stripe-signature": f"t={stamp},v1={mac}", "content-type": "application/json"}
    mac = hmac.new(secret.encode(), stamp.encode() + b":" + body, hashlib.sha256).hexdigest()
    return body, {"paddle-signature": f"ts={stamp};h1={mac}", "content-type": "application/json"}
