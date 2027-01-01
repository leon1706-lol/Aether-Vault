"""Decisions of the accounts area that need no file, network or clock."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation


def euro_cents(amount: str) -> int | None:
    """"20" or "7.50" as cents; None for `off`. Anything else raises ValueError."""
    if amount.lower() == "off":
        return None
    try:
        value = Decimal(amount) * 100
    except InvalidOperation:
        value = None
    if value is None or not value.is_finite() or value != value.to_integral_value() or value < 0:
        raise ValueError(amount)
    return int(value)


def masked_token(token: str) -> str:
    """The last four characters, the rest hidden."""
    return f"{'*' * max(len(token) - 4, 0)}{token[-4:]}"
