"""Stripe over its REST API (https://api.stripe.com). The owner is the seller and must report VAT themselves."""
from __future__ import annotations

import json
import time

from . import base

API = "https://api.stripe.com"
VERSION = "2026-11-18.endive"
_KEYS = {"sandbox": ("sk_test_", "rk_test_"), "live": ("sk_live_", "rk_live_")}
name = "stripe"


async def _call(method: str, path: str, data: dict | None = None, key: str | None = None) -> dict:
    headers = {"Stripe-Version": VERSION}
    if key:
        headers["Idempotency-Key"] = key
    return await base.request(method, API + path, data=data, headers=headers,
                              auth=(base.secret("AV_STRIPE_SECRET_KEY", _KEYS), ""))


async def create_price(cents: int, currency: str, label: str) -> str:
    body = await _call("POST", "/v1/prices", {
        "currency": currency.lower(), "unit_amount": cents, "recurring[interval]": "month",
        "tax_behavior": "exclusive", "product_data[name]": label})
    return body["id"]


async def free_month(subscription_id: str, key: str) -> None:
    """One invoice at 100% off."""
    coupon = await _call("POST", "/v1/coupons", {"percent_off": 100, "duration": "once", "max_redemptions": 1},
                         key=f"coupon:{key}")
    await _call("POST", f"/v1/subscriptions/{subscription_id}", {"discounts[0][coupon]": coupon["id"]},
                key=f"free:{key}")


async def create_checkout(*, ref: str, items: list[tuple[str, int]], email: str, company: bool,
                          success_url: str, cancel_url: str) -> str:
    data = {"mode": "subscription", "success_url": success_url, "cancel_url": cancel_url, "client_reference_id": ref,
            "customer_email": email, "metadata[av_ref]": ref, "subscription_data[metadata][av_ref]": ref,
            "automatic_tax[enabled]": "true", "billing_address_collection": "required"}
    if company:
        data["tax_id_collection[enabled]"] = "true"
    for index, (price, quantity) in enumerate(items):
        data[f"line_items[{index}][price]"] = price
        data[f"line_items[{index}][quantity]"] = quantity
    return (await _call("POST", "/v1/checkout/sessions", data, key=f"checkout:{ref}"))["url"]


async def portal_url(customer_id: str, subscription_id: str, return_url: str) -> str:
    body = await _call("POST", "/v1/billing_portal/sessions", {"customer": customer_id, "return_url": return_url})
    return body["url"]


async def change_items(subscription_id: str, items: list[tuple[str, int]], prorate: bool) -> None:
    """Replaces the subscription's items. `prorate` charges the difference now; otherwise it counts from renewal."""
    current = (await _call("GET", f"/v1/subscriptions/{subscription_id}"))["items"]["data"]
    by_price = {item["price"]["id"]: item["id"] for item in current}
    data = {"proration_behavior": "always_invoice" if prorate else "none"}
    wanted = dict(items)
    index = 0
    for price, quantity in wanted.items():
        if price in by_price:
            data[f"items[{index}][id]"] = by_price[price]
        else:
            data[f"items[{index}][price]"] = price
        data[f"items[{index}][quantity]"] = quantity
        index += 1
    for price, item_id in by_price.items():
        if price not in wanted:
            data[f"items[{index}][id]"] = item_id
            data[f"items[{index}][deleted]"] = "true"
            index += 1
    await _call("POST", f"/v1/subscriptions/{subscription_id}", data)


async def cancel(subscription_id: str) -> None:
    await _call("POST", f"/v1/subscriptions/{subscription_id}", {"cancel_at_period_end": "true"})


async def charge_usage(*, customer_id: str, subscription_id: str, cents: int, currency: str, description: str,
                       key: str) -> None:
    await _call("POST", "/v1/invoiceitems", {
        "customer": customer_id, "subscription": subscription_id, "amount": cents, "currency": currency.lower(),
        "description": description}, key=key)


def verify_webhook(headers, body: bytes, now: float | None = None) -> dict:
    timestamp, candidates = "", []
    for part in headers.get("stripe-signature", "").split(","):
        key, _, value = part.strip().partition("=")
        if key == "t":
            timestamp = value
        elif key == "v1":
            candidates.append(value)
    base.check_signature(base.secret("AV_STRIPE_WEBHOOK_SECRET"), timestamp.encode() + b"." + body, candidates,
                         timestamp, 300, time.time() if now is None else now)
    return json.loads(body)


def _invoice_subscription(invoice: dict) -> str | None:
    details = (invoice.get("parent") or {}).get("subscription_details") or {}
    return details.get("subscription") or invoice.get("subscription")


async def parse_event(payload: dict) -> base.Event | None:
    kind, data = payload.get("type", ""), (payload.get("data") or {}).get("object") or {}
    common = {"event_id": payload["id"], "occurred_at": base.from_unix(payload.get("created"))}
    if kind == "checkout.session.completed":
        return base.Event(kind="checkout", ref=data.get("client_reference_id"), subscription_id=data.get("subscription"),
                          customer_id=data.get("customer"), **common)
    if kind.startswith("customer.subscription."):
        items = (data.get("items") or {}).get("data") or []
        status = data.get("status")
        ended = kind.endswith(".deleted") or status in ("canceled", "incomplete_expired")
        end = base.from_unix(items[0].get("current_period_end")) if items else None
        return base.Event(
            kind="ended" if ended else "subscription", ref=(data.get("metadata") or {}).get("av_ref"),
            subscription_id=data.get("id"), customer_id=data.get("customer"),
            status={"active": "active", "trialing": "active", "past_due": "past_due", "unpaid": "past_due"}.get(status),
            items=[(i["price"]["id"], i.get("quantity", 1)) for i in items],
            period_start=base.from_unix(items[0].get("current_period_start")) if items else None, period_end=end,
            cancel_at=base.from_unix(data.get("cancel_at")) or (end if data.get("cancel_at_period_end") else None),
            **common)
    if kind in ("invoice.paid", "invoice.payment_failed"):
        return base.Event(kind="paid" if kind == "invoice.paid" else "payment_failed",
                          subscription_id=_invoice_subscription(data), customer_id=data.get("customer"), **common)
    if kind == "charge.refunded" and data.get("refunded"):  # a partial refund leaves the plan alone
        return base.Event(kind="refunded", customer_id=data.get("customer"), **common)
    if kind == "charge.dispute.created":
        charge = await _call("GET", f"/v1/charges/{data['charge']}")
        return base.Event(kind="refunded", customer_id=charge.get("customer"), **common)
    return None
