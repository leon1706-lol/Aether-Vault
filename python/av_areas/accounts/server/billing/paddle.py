"""Paddle Billing over its REST API. Paddle sells in its own name and handles VAT."""
from __future__ import annotations

import json
import os
import time

from . import base

API = {"sandbox": "https://sandbox-api.paddle.com", "live": "https://api.paddle.com"}
_KEYS = {"sandbox": ("pdl_sdbx_",), "live": ("pdl_live_",)}
name = "paddle"


async def _call(method: str, path: str, data: dict | None = None) -> dict:
    headers = {"Authorization": f"Bearer {base.secret('AV_PADDLE_API_KEY', _KEYS)}", "Paddle-Version": "1"}
    return (await base.request(method, API[base.mode()] + path, json=data, headers=headers))["data"]


async def create_price(cents: int, currency: str, label: str) -> str:
    body = await _call("POST", "/prices", {
        "product_id": base.secret("AV_PADDLE_PRODUCT_ID"), "description": label, "name": label,
        "billing_cycle": {"interval": "month", "frequency": 1}, "tax_mode": "external",
        "unit_price": {"amount": str(cents), "currency_code": currency}, "quantity": {"minimum": 1, "maximum": 100000}})
    return body["id"]


def _items(items: list[tuple[str, int]]) -> list[dict]:
    return [{"price_id": price, "quantity": quantity} for price, quantity in items]


async def create_checkout(*, ref: str, items: list[tuple[str, int]], email: str, company: bool,
                          success_url: str, cancel_url: str) -> str:
    """The URL is the owner's default payment link with `?_ptxn=`; Paddle's script on that page opens the checkout."""
    body = await _call("POST", "/transactions", {"items": _items(items), "custom_data": {"av_ref": ref}})
    url = (body.get("checkout") or {}).get("url")
    if not url:
        raise base.BillingError("billing_not_configured", 503, missing="default payment link at Paddle")
    return url


async def free_month(subscription_id: str, key: str) -> None:
    """One billing period at 100% off. Paddle takes no idempotency key; the caller records what it did."""
    discount = await _call("POST", "/discounts", {"description": f"Referral month {key}", "type": "percentage",
                                                  "amount": "100", "recur": False})
    await _call("PATCH", f"/subscriptions/{subscription_id}",
                {"discount": {"id": discount["id"], "effective_from": "next_billing_period"}})


async def portal_url(customer_id: str, subscription_id: str, return_url: str) -> str:
    body = await _call("POST", f"/customers/{customer_id}/portal-sessions", {"subscription_ids": [subscription_id]})
    return body["urls"]["general"]["overview"]


async def change_items(subscription_id: str, items: list[tuple[str, int]], prorate: bool) -> None:
    await _call("PATCH", f"/subscriptions/{subscription_id}", {
        "items": _items(items), "proration_billing_mode": "prorated_immediately" if prorate else "do_not_bill"})


async def cancel(subscription_id: str) -> None:
    await _call("POST", f"/subscriptions/{subscription_id}/cancel", {"effective_from": "next_billing_period"})


async def charge_usage(*, customer_id: str, subscription_id: str, cents: int, currency: str, description: str,
                       key: str) -> None:
    """Paddle has no idempotency key here; the caller records `key` before calling."""
    await _call("POST", f"/subscriptions/{subscription_id}/charge", {
        "effective_from": "next_billing_period",
        "items": [{"quantity": 1, "price": {
            "product_id": base.secret("AV_PADDLE_PRODUCT_ID"), "description": description, "name": "Extra storage",
            "tax_mode": "external", "unit_price": {"amount": str(cents), "currency_code": currency}}}]})


def verify_webhook(headers, body: bytes, now: float | None = None) -> dict:
    timestamp, candidates = "", []
    for part in headers.get("paddle-signature", "").split(";"):
        key, _, value = part.strip().partition("=")
        if key == "ts":
            timestamp = value
        elif key == "h1":
            candidates.append(value)
    base.check_signature(base.secret("AV_PADDLE_WEBHOOK_SECRET"), timestamp.encode() + b":" + body, candidates,
                         timestamp, int(os.environ.get("AV_PADDLE_WEBHOOK_TOLERANCE", "5")),
                         time.time() if now is None else now)
    return json.loads(body)


async def parse_event(payload: dict) -> base.Event | None:
    kind, data = payload.get("event_type", ""), payload.get("data") or {}
    common = {"event_id": payload["event_id"], "occurred_at": base.from_iso(payload.get("occurred_at")),
              "ref": (data.get("custom_data") or {}).get("av_ref"), "customer_id": data.get("customer_id")}
    if kind.startswith("subscription."):
        period = data.get("current_billing_period") or {}
        change = data.get("scheduled_change") or {}
        status = data.get("status")
        return base.Event(
            kind="ended" if status == "canceled" else "subscription", subscription_id=data.get("id"),
            status={"active": "active", "trialing": "active", "past_due": "past_due", "paused": "past_due"}.get(status),
            items=[((i.get("price") or {}).get("id"), i.get("quantity", 1)) for i in data.get("items") or []],
            period_start=base.from_iso(period.get("starts_at")), period_end=base.from_iso(period.get("ends_at")),
            cancel_at=base.from_iso(change.get("effective_at")) if change.get("action") == "cancel" else None, **common)
    if kind in ("transaction.completed", "transaction.payment_failed"):
        return base.Event(kind="paid" if kind.endswith("completed") else "payment_failed",
                          subscription_id=data.get("subscription_id"), **common)
    if (kind.startswith("adjustment.") and data.get("action") in ("refund", "chargeback")
            and data.get("status") == "approved" and data.get("type") != "partial"):
        return base.Event(kind="refunded", subscription_id=data.get("subscription_id"), **common)
    return None
