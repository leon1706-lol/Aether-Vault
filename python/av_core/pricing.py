"""Plan catalog and the one price formula. Money is whole cents; storage is whole GB of `gb_bytes`."""
from __future__ import annotations

import json
from pathlib import Path

CATALOG_PATH = Path(__file__).with_name("plans.json")


class PricingError(ValueError):
    """A plan, user count or amount that cannot be priced."""


#: Prices changed on this server (`price_book` rows), filled by `price_book.refresh`.
_OVERRIDES: dict[str, dict] = {}
_SECTIONS = {"plan": "plans", "discount": "discounts", "service": "services"}


def shipped_catalog(path: Path | None = None) -> dict:
    """The catalog as released."""
    return json.loads((path or CATALOG_PATH).read_text(encoding="utf-8"))


def set_overrides(overrides: dict[str, dict]) -> None:
    _OVERRIDES.clear()
    _OVERRIDES.update(overrides)


def load_catalog(path: Path | None = None) -> dict:
    """A fresh copy of the catalog in force: the released one plus this server's price changes."""
    catalog = shipped_catalog(path)
    if path is None:
        for key, values in _OVERRIDES.items():
            kind, _, name = key.partition(":")
            entry = catalog[_SECTIONS[kind]].get(name)
            if entry is not None:  # a release may have dropped what an old override names
                entry.update(values)
    return catalog


def plan_of(plan_id: str, catalog: dict | None = None) -> dict:
    plans = (catalog or load_catalog())["plans"]
    if plan_id not in plans:
        raise PricingError(f"unknown plan '{plan_id}'; known: {sorted(plans)}")
    return plans[plan_id]


def features_of(plan_id: str, catalog: dict | None = None) -> list[str]:
    """Every feature of the plan, including those of all plans below it."""
    catalog = catalog or load_catalog()
    plan_of(plan_id, catalog)
    order = catalog["order"]
    return [f for name in order[: order.index(plan_id) + 1] for f in catalog["plans"][name]["features"]]


def is_paid(plan_id: str, catalog: dict | None = None) -> bool:
    plan = plan_of(plan_id, catalog)
    return plan["base"] > 0 or plan["per_user"] > 0


def round_half_up(numerator: int, denominator: int) -> int:
    """`numerator / denominator` rounded half up, for non-negative integers."""
    return (2 * numerator + denominator) // (2 * denominator)


def with_vat(net_cents: int, vat_basis_points: int) -> int:
    """Gross price; the rate is in basis points (19% = 1900)."""
    return net_cents + round_half_up(net_cents * vat_basis_points, 10_000)


def included_storage_gb(plan_id: str, users: int, catalog: dict | None = None) -> int:
    plan = plan_of(plan_id, catalog)
    return plan["storage_gb"] + plan["storage_per_user_gb"] * users


def _count(value: int, name: str, minimum: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
        raise PricingError(f"{name} must be a whole number of at least {minimum}")
    return value


def invoice_lines(plan_id: str, users: int, stored_gb: int = 0, discounts: tuple[int, ...] = (), cap: int | None = None,
                  catalog: dict | None = None) -> dict:
    """One month, net of VAT. `discounts` are percentages of which only the largest counts, on base and users.
    `cap` is the customer's monthly maximum for extra storage; without one no extra storage is charged."""
    catalog = catalog or load_catalog()
    plan = plan_of(plan_id, catalog)
    _count(users, "users", 1)
    _count(stored_gb, "stored_gb", 0)
    if plan["max_users"] is not None and users > plan["max_users"]:
        raise PricingError(f"the {plan['title']} plan allows at most {plan['max_users']} users")
    if cap is not None:
        _count(cap, "cap", 0)
    percent = max(discounts, default=0)
    if not isinstance(percent, int) or not 0 <= percent <= 100:
        raise PricingError("a discount is a whole percentage from 0 to 100")

    extra_users = 0 if plan["included_users"] is None else max(0, users - plan["included_users"])
    base = plan["base"]
    user_cents = extra_users * plan["per_user"]
    extra_gb = max(0, stored_gb - included_storage_gb(plan_id, users, catalog))
    storage = min(extra_gb * plan["overage_cents_per_gb"], cap or 0)
    discount = round_half_up((base + user_cents) * percent, 100)

    lines = [{"kind": "base", "cents": base},
             {"kind": "users", "quantity": extra_users, "unit_cents": plan["per_user"], "cents": user_cents},
             {"kind": "storage", "quantity": extra_gb, "unit_cents": plan["overage_cents_per_gb"], "cents": storage}]
    if discount:
        lines.append({"kind": "discount", "percent": percent, "cents": -discount})
    return {"plan": plan_id, "currency": catalog["currency"], "lines": lines, "total_cents": base + user_cents + storage - discount}
