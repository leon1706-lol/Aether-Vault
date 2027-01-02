"""Per-tenant entitlements for commercially licensed deployments: which paid features a tenant may use and how many
active users it may have. Stored under `tenants.settings["entitlements"]`. A tenant with no entitlements record is
unrestricted, so an existing deployment behaves exactly as before until an operator sets a plan."""
from __future__ import annotations

from av_core import pricing

KEY = "entitlements"
FEATURES = ("sso", "scim", "audit_export", "rsi")


def _plans() -> dict:
    """Entitlement defaults per sellable plan; `community` is the self-hosted record that unlocks nothing."""
    catalog = pricing.load_catalog()
    plans = {"community": {"seats": 0, "features": []}}
    for name in catalog["order"]:
        features = sorted(set(pricing.features_of(name, catalog)) & set(FEATURES))
        everything = set(FEATURES) - {"rsi"} <= set(features)
        plans[name] = {"seats": catalog["plans"][name]["max_users"] or 0, "features": ["*"] if everything else features}
    return plans


PLANS = _plans()


class EntitlementError(ValueError):
    """An entitlements document that is not well formed."""


def normalize(document: dict) -> dict:
    """A validated copy: `plan` (a known plan or "custom"), `seats` (0 = unlimited), `features` (names or "*")."""
    plan = document.get("plan", "custom")
    if plan != "custom" and plan not in PLANS:
        raise EntitlementError(f"plan must be one of {sorted(PLANS)} or 'custom'")
    base = PLANS.get(plan, {"seats": 0, "features": []})
    seats = document.get("seats", base["seats"])
    features = document.get("features", base["features"])
    if not isinstance(seats, int) or isinstance(seats, bool) or seats < 0:
        raise EntitlementError("seats must be a non-negative integer (0 = unlimited)")
    if not isinstance(features, list) or any(not isinstance(f, str) for f in features):
        raise EntitlementError("features must be a list of names")
    unknown = sorted(set(features) - set(FEATURES) - {"*"})
    if unknown:
        raise EntitlementError(f"unknown feature(s) {unknown}; known: {list(FEATURES)} or '*'")
    return {"plan": plan, "seats": seats, "features": sorted(set(features))}


def of(settings: dict | None) -> dict | None:
    """The tenant's entitlements, or None when it has none (unrestricted)."""
    record = (settings or {}).get(KEY)
    return record if isinstance(record, dict) else None


def allows(settings: dict | None, feature: str) -> bool:
    record = of(settings)
    return record is None or "*" in record.get("features", []) or feature in record.get("features", [])


def seat_limit(settings: dict | None) -> int:
    """Active users allowed; 0 means unlimited."""
    record = of(settings)
    return int(record.get("seats", 0)) if record else 0


async def settings_of(db, tenant_id: str) -> dict | None:
    from sqlalchemy import select

    from .models import DBTenant

    return (await db.execute(select(DBTenant.settings).where(DBTenant.id == tenant_id))).scalar_one_or_none()


async def require_feature(db, tenant_id: str, feature: str) -> None:
    """HTTP 403 `entitlement_denied` when the tenant has a record that leaves `feature` out."""
    from fastapi import HTTPException

    if not allows(await settings_of(db, tenant_id), feature):
        raise HTTPException(status_code=403, detail=f"entitlement_denied: this tenant's plan does not include '{feature}'")


async def require_seat(db, tenant_id: str) -> None:
    """HTTP 403 `entitlement_denied` when creating one more user would exceed the plan's seats."""
    from fastapi import HTTPException
    from sqlalchemy import func, select

    from .models import DBUser

    limit = seat_limit(await settings_of(db, tenant_id))
    if not limit:
        return
    active = (await db.execute(select(func.count()).select_from(DBUser).where(
        DBUser.tenant_id == tenant_id, DBUser.deleted_at.is_(None), DBUser.status != "suspended"))).scalar() or 0
    if active >= limit:
        raise HTTPException(status_code=403, detail=f"entitlement_denied: all {limit} seats of this plan are in use")


def with_entitlements(settings: dict | None, document: dict | None) -> dict:
    """`settings` with the entitlements replaced (or removed when `document` is None)."""
    merged = dict(settings or {})
    if document is None:
        merged.pop(KEY, None)
    else:
        merged[KEY] = normalize(document)
    return merged
