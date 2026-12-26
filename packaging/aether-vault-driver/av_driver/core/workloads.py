"""Named workloads and their limits (`av driver workload`): a mount made for one takes its bandwidth and cache caps."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from av_driver.core.files import atomic_write_json, driver_home
from av_driver.errors import DriverError

PATTERNS = ("sequential", "shard", "random")
KEYS = ("bandwidth_mbps", "cache_gb", "pattern", "shards", "seed")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_UNITS = {"k": 10**3, "m": 10**6, "g": 10**9, "t": 10**12}
_AMOUNT = re.compile(r"^(\d+(?:\.\d+)?)\s*([kmgt]?)(i?)(b?)(/s)?$", re.IGNORECASE)


def amount(value: object, what: str) -> int:
    """Bytes (per second) from a number or a text like 500M, 20GiB or 50MB/s."""
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    found = _AMOUNT.match(value.strip()) if isinstance(value, str) else None
    if found:
        number, unit, binary = float(found[1]), found[2].lower(), found[3]
        base = 1024 ** ("kmgt".index(unit) + 1) if unit and binary else _UNITS.get(unit, 1)
        if int(number * base) > 0:
            return int(number * base)
    raise DriverError("validation", f"{what} needs a size like 500M or 20G, not {value!r}")


def path() -> Path:
    return driver_home() / "workloads.json"


def load() -> dict[str, dict[str, Any]]:
    try:
        stored = json.loads(path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise DriverError("validation", f"{path()} cannot be read: {exc}") from exc
    if not isinstance(stored, dict) or stored.get("version") != 1:
        raise DriverError("format_unsupported", f"{path()} was written by a newer AV Driver")
    return dict(stored.get("workloads", {}))


def _save(workloads: dict[str, dict[str, Any]]) -> None:
    driver_home().mkdir(parents=True, exist_ok=True)
    atomic_write_json(path(), {"version": 1, "workloads": workloads})


def _checked(limits: dict[str, Any]) -> dict[str, Any]:
    unknown = sorted(set(limits) - set(KEYS))
    if unknown:
        raise DriverError("validation", f"a workload has no limit '{unknown[0]}': {', '.join(KEYS)}")
    for key in ("bandwidth_mbps", "cache_gb"):
        value = limits.get(key)
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value <= 1 << 20):
            raise DriverError("validation", f"{key} must be a number above 0")
    if limits.get("pattern") not in (None, *PATTERNS):
        raise DriverError("validation", f"pattern is one of: {', '.join(PATTERNS)}")
    shards, seed = limits.get("shards"), limits.get("seed")
    if shards is not None and (not isinstance(shards, str) or not 0 < len(shards) <= 200):
        raise DriverError("validation", "shards is a pattern like 'data/*.tar'")
    if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int) or seed < 0):
        raise DriverError("validation", "seed is a whole number, 0 or more")
    return {k: v for k, v in limits.items() if v is not None}


def register(name: str, **limits: Any) -> dict[str, Any]:
    """Adds a workload or replaces its limits."""
    if not _NAME.match(name):
        raise DriverError("validation", f"'{name}' is not a workload name: letters, digits, '-', '_' and '.'")
    workloads = load()
    workloads[name] = _checked(limits)
    _save(workloads)
    return {"name": name, **workloads[name]}


def get(name: str) -> dict[str, Any]:
    found = load().get(name)
    if found is None:
        raise DriverError("not_found", f"no workload is named '{name}'; register it with: av driver workload register {name}")
    return {"name": name, **found}


def set_limits(name: str, **limits: Any) -> dict[str, Any]:
    """Changes only the limits given; a limit given as 0 is removed."""
    current = get(name)
    current.pop("name")
    merged = {**current, **{k: v for k, v in limits.items() if v is not None}}
    return register(name, **{k: v for k, v in merged.items() if v != 0})


def remove(name: str) -> None:
    workloads = load()
    if workloads.pop(name, None) is None:
        raise DriverError("not_found", f"no workload is named '{name}'")
    _save(workloads)


def listing() -> list[dict[str, Any]]:
    return [{"name": name, **limits} for name, limits in sorted(load().items())]


def mount_limits(workload: str | None, cache_limit: object = None, bandwidth: object = None,
                 global_mbps: float | None = None) -> tuple[int | None, int | None]:
    """(cache bytes, bytes per second) of one mount: the lowest of what the mount, its workload and the settings allow.
    A workload that is not registered has no limits of its own."""
    own = load().get(workload or "", {})
    caches = [amount(cache_limit, "--cache-limit")] if cache_limit else []
    if own.get("cache_gb"):
        caches.append(int(own["cache_gb"] * 2**30))
    rates = [amount(bandwidth, "--bandwidth")] if bandwidth else []
    rates += [int(mbps * 125_000) for mbps in (own.get("bandwidth_mbps"), global_mbps) if mbps]
    return (min(caches) if caches else None), (min(rates) if rates else None)
