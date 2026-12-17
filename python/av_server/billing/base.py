"""What both payment providers have in common: the mode switch, the HTTP client, signatures and the event shape."""
from __future__ import annotations

import hashlib
import hmac
import os
from dataclasses import dataclass
from datetime import datetime, timezone

import httpx

MODES = ("off", "sandbox", "live")
PROVIDERS = ("stripe", "paddle")
#: Tests put a fake provider here; None means the real network.
transport: httpx.AsyncBaseTransport | None = None


class BillingError(Exception):
    """A refusal with a stable code; `status` is the HTTP status the route answers with."""

    def __init__(self, code: str, status: int = 409, **extra):
        super().__init__(code)
        self.code, self.status, self.extra = code, status, extra


def mode() -> str:
    value = os.environ.get("AV_BILLING_MODE", "off").strip().lower() or "off"
    if value not in MODES:
        raise RuntimeError(f"AV_BILLING_MODE must be one of {', '.join(MODES)}")
    return value


def new_purchase_provider() -> str:
    value = os.environ.get("AV_BILLING_PROVIDER", "stripe").strip().lower() or "stripe"
    if value not in PROVIDERS:
        raise RuntimeError(f"AV_BILLING_PROVIDER must be one of {', '.join(PROVIDERS)}")
    return value


def secret(name: str, prefixes: dict[str, tuple[str, ...]] | None = None) -> str:
    """A credential from the environment. A live key in sandbox mode (or the reverse) is refused: it would charge
    real cards from a test."""
    value = os.environ.get(name, "").strip()
    if not value:
        raise BillingError("billing_not_configured", 503, missing=name)
    if prefixes and not value.startswith(prefixes.get(mode(), ())):
        raise BillingError("billing_key_wrong_mode", 503, variable=name)
    return value


async def request(method: str, url: str, **kwargs) -> dict:
    async with httpx.AsyncClient(transport=transport, timeout=20) as client:
        try:
            resp = await client.request(method, url, **kwargs)
        except httpx.HTTPError:
            raise BillingError("provider_unreachable", 502)
    if resp.status_code >= 400:
        # The provider's text can echo customer data, so only the status travels on.
        raise BillingError("provider_refused", 502, provider_status=resp.status_code)
    return resp.json()


def check_signature(secret_value: str, signed: bytes, candidates: list[str], timestamp: str, tolerance: int,
                    now: float) -> None:
    expected = hmac.new(secret_value.encode(), signed, hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(expected.encode(), c.encode()) for c in candidates):
        raise BillingError("bad_signature", 400)
    if not timestamp.isdigit() or abs(now - int(timestamp)) > tolerance:
        raise BillingError("stale_signature", 400)


def from_unix(value) -> datetime | None:
    """Naive UTC."""
    return datetime.fromtimestamp(int(value), timezone.utc).replace(tzinfo=None) if value else None


def from_iso(value) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc).replace(tzinfo=None)


@dataclass
class Event:
    """A verified provider notification in one shape. `kind`: checkout (only links ids), subscription (current
    state), ended, paid, payment_failed, refunded."""

    event_id: str
    kind: str
    occurred_at: datetime
    ref: str | None = None            # our subscription row
    subscription_id: str | None = None
    customer_id: str | None = None
    status: str | None = None         # active | past_due | canceled
    items: list[tuple[str, int]] | None = None  # (provider price id, quantity)
    period_start: datetime | None = None
    period_end: datetime | None = None
    cancel_at: datetime | None = None
