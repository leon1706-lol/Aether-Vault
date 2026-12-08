"""Unit handling on top of pint: parse, dimensional compatibility, conversion, and a check of
recorded metrics against expected units. A metric's unit is the sibling metric `<key>__unit`
(`av commit --metric alt=11000 --metric alt__unit=m`): the commit contract already allows
string metric values, so no format change is needed."""
from __future__ import annotations

from .formats import MissingExtra, SciError

UNIT_SUFFIX = "__unit"
_registry: dict = {}


def registry():
    if "r" not in _registry:
        try:
            import pint
        except ImportError:
            raise MissingExtra("pint", "sci", "unit checks") from None
        _registry["r"] = pint.UnitRegistry()
    return _registry["r"]


def parse(text: str):
    """A pint Unit; "", "1" and "dimensionless" are the dimensionless unit."""
    ureg = registry()
    text = (text or "").strip()
    if text in ("", "1", "dimensionless", "-"):
        return ureg.dimensionless
    try:
        return ureg.Unit(text)
    except Exception as error:
        raise SciError(f"unknown unit {text!r}: {str(error)[:100]}") from None


def dimensionality(text: str) -> str:
    return str(parse(text).dimensionality)


def compatible(a: str, b: str) -> bool:
    return parse(a).dimensionality == parse(b).dimensionality


def convert(value: float, src: str, dst: str) -> float:
    """`value` in `src` expressed in `dst` (offset units like degC work). Incompatible units raise `SciError`."""
    ureg = registry()
    if not compatible(src, dst):
        raise SciError(f"cannot convert {src!r} ({dimensionality(src)}) to {dst!r} ({dimensionality(dst)})")
    return float(ureg.Quantity(value, parse(src)).to(parse(dst)).magnitude)


def check_metrics(metrics: dict, expect: dict[str, str]) -> list[dict]:
    """One row per expected key: its value, recorded unit, expected unit, whether they are
    dimensionally compatible, and the value converted to the expected unit.
    status is ok | converted (compatible but a different unit) | no_unit | no_metric | incompatible."""
    rows = []
    for key, want in expect.items():
        row = {"key": key, "expected": want, "value": None, "unit": None, "converted": None, "status": "ok"}
        if key not in metrics:
            row["status"] = "no_metric"
        else:
            row["value"] = metrics[key]
            unit = metrics.get(key + UNIT_SUFFIX)
            row["unit"] = unit if isinstance(unit, str) and unit else None
            if row["unit"] is None:
                row["status"] = "no_unit"
            elif not compatible(row["unit"], want):
                row["status"] = "incompatible"
            elif isinstance(row["value"], (int, float)) and not isinstance(row["value"], bool):
                row["converted"] = convert(float(row["value"]), row["unit"], want)
                if parse(row["unit"]) != parse(want):
                    row["status"] = "converted"
            else:
                row["status"] = "no_metric"
        rows.append(row)
    return rows
