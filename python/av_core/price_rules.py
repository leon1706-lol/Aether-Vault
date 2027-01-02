"""Reading and changing prices in a catalog; no database, so `av owner price` can use it on a source checkout."""
from __future__ import annotations

import copy
from decimal import Decimal, InvalidOperation

#: command field -> (catalog field, is money, may be "none")
PLAN_FIELDS = {"base": ("base", True, False), "per_user": ("per_user", True, False),
               "included_users": ("included_users", False, True), "max_users": ("max_users", False, True),
               "storage_gb": ("storage_gb", False, False), "storage_per_user_gb": ("storage_per_user_gb", False, False),
               "overage": ("overage_cents_per_gb", True, False)}
DISCOUNT_FIELDS = {"percent": ("percent", False, False), "limit": ("limit", False, False)}
SERVICE_FIELDS = {"base": ("base", True, False)}
#: Where each kind of target lives in the catalog.
SECTIONS = {"plan": ("plans", PLAN_FIELDS), "discount": ("discounts", DISCOUNT_FIELDS),
            "service": ("services", SERVICE_FIELDS)}
STORAGE_CENTS_PER_GB = Decimal("0.649")  # €6.49 per TB a month
FEE_PERCENT, FEE_FIXED_CENTS = 5, 46


class PriceError(ValueError):
    pass


# ---------------------------------------------------------------------------
# Targets, values and changes
# ---------------------------------------------------------------------------

def split_target(target: str) -> tuple[str, str]:
    """"team" -> ("plan", "team"); "discount:founding" -> ("discount", "founding")."""
    kind, sep, name = target.partition(":")
    if not sep:
        kind, name = "plan", target
    if kind not in SECTIONS or not name:
        raise PriceError(f"unknown price '{target}'")
    return kind, name


def parse_value(field: str, is_money: bool, nullable: bool, raw) -> int | None:
    """Money is given in euros and stored in cents; everything else is a whole number."""
    if nullable and str(raw).lower() == "none":
        return None
    try:
        number = Decimal(str(raw)) * (100 if is_money else 1)
    except InvalidOperation:
        raise PriceError(f"{field}: '{raw}' is not a number")
    if not number.is_finite() or number != number.to_integral_value() or number < 0:
        raise PriceError(f"{field}: '{raw}' is not a valid amount")
    return int(number)


def _entry(catalog: dict, kind: str, name: str) -> dict:
    section = catalog[SECTIONS[kind][0]]
    if name not in section:
        raise PriceError(f"unknown {kind} '{name}'; known: {', '.join(sorted(section))}")
    return section[name]


def set_values(catalog: dict, target: str, values: dict) -> list[dict]:
    """[{key, old, new}] for `values` ({command field: text or number}); only fields that really change."""
    kind, name = split_target(target)
    entry, fields = _entry(catalog, kind, name), SECTIONS[kind][1]
    old, new = {}, {}
    for given, raw in values.items():
        if given not in fields:
            raise PriceError(f"{kind}s have no '{given}'; possible: {', '.join(fields)}")
        field, is_money, nullable = fields[given]
        if field not in entry:
            raise PriceError(f"{target} has no '{given}'")
        value = parse_value(given, is_money, nullable, raw)
        if field == "percent" and value is not None and value > 100:
            raise PriceError("percent: at most 100")
        if value != entry[field]:
            old[field], new[field] = entry[field], value
    return [{"key": f"{kind}:{name}", "old": old, "new": new}] if new else []


def parse_by(text: str) -> tuple[bool, Decimal]:
    """(is a percentage, amount) from "+10%" or "-2" (euros)."""
    raw = str(text).strip()
    percent = raw.endswith("%")
    try:
        amount = Decimal(raw.removesuffix("%"))
    except InvalidOperation:
        raise PriceError(f"--by: '{text}' is neither a percentage nor an amount")
    if not amount.is_finite() or (percent and amount < -100):
        raise PriceError(f"--by: '{text}' is out of range")
    return percent, amount


def rounded(cents: Decimal) -> int:
    """Whole euros from €20 up, €0.50 steps below, halves upwards."""
    step = Decimal(100 if cents >= 2000 else 50)
    return int((cents / step + Decimal("0.5")).to_integral_value(rounding="ROUND_FLOOR") * step)


def adjust(catalog: dict, plans: list[str], by: str, exact: bool = False) -> list[dict]:
    """Moves base and per-user prices of the plans; free plans and zero amounts stay."""
    percent, amount = parse_by(by)
    changes = []
    for name in plans:
        entry = _entry(catalog, "plan", name)
        old, new = {}, {}
        for field in ("base", "per_user"):
            if not entry[field]:
                continue
            moved = entry[field] * (100 + amount) / 100 if percent else entry[field] + amount * 100
            if moved < 0:
                raise PriceError(f"{name}: the price would be below zero")
            value = int((moved + Decimal("0.5")).to_integral_value(rounding="ROUND_FLOOR")) if exact else rounded(Decimal(moved))
            if value != entry[field]:
                old[field], new[field] = entry[field], value
        if new:
            changes.append({"key": f"plan:{name}", "old": old, "new": new})
    return changes


def apply_to(catalog: dict, changes: list[dict], field: str = "new") -> dict:
    """A copy of the catalog with every change's `field` values written in."""
    result = copy.deepcopy(catalog)
    for change in changes:
        kind, name = split_target(change["key"])
        result[SECTIONS[kind][0]][name].update(change[field])
    return result


def below_cost(catalog: dict) -> list[str]:
    """Plans whose price would not pay the provider fee and the included storage."""
    warnings = []
    for name, plan in catalog["plans"].items():
        if not (plan["base"] or plan["per_user"]):
            continue
        users = plan["included_users"] or 1
        price = plan["base"] or plan["per_user"] * users
        storage = plan["storage_gb"] + plan["storage_per_user_gb"] * users
        cost = storage * STORAGE_CENTS_PER_GB + price * Decimal(FEE_PERCENT) / 100 + FEE_FIXED_CENTS
        if price < cost:
            warnings.append(f"{name}: price below cost ({price / 100:.2f} against {cost / 100:.2f} a month)")
        if plan["per_user"] and plan["base"] and plan["per_user"] < FEE_FIXED_CENTS:
            warnings.append(f"{name}: an extra user costs less than the payment fee")
    if catalog["plans"]["pro"]["overage_cents_per_gb"] < STORAGE_CENTS_PER_GB:
        warnings.append("extra storage is priced below its cost")
    return warnings
