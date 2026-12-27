"""`safemode.json`: recent crashes and whether safe mode is on (rules and proofs: `av_driver.rules.safemode`)."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from av_driver.core.files import atomic_write_json, driver_home, read_versioned
from av_driver.errors import DriverError
from av_driver.rules import safemode as rule

VERSION = 1


def path() -> Path:
    return driver_home() / "safemode.json"


def _load() -> dict[str, Any]:
    return read_versioned(path(), VERSION, {"version": VERSION, "safe": False, "crashes": [], "reason": None})


def status() -> dict[str, Any]:
    data = _load()
    return {"safe": bool(data.get("safe")), "crashes": len(data.get("crashes", [])), "reason": data.get("reason"),
            "log": str(driver_home() / "logs" / "driver.log")}


def active() -> bool:
    return bool(_load().get("safe"))


def allows(part: str) -> bool:
    """Whether an optional part may run now; for parts that step aside quietly instead of refusing."""
    return rule.allowed(part, active())


def require(part: str, what: str) -> None:
    """Refuses an optional part while safe mode is on."""
    if not rule.allowed(part, active()):
        raise DriverError("safe_mode", f"{what} is off in safe mode: see 'av driver safe-mode status', leave with 'av driver safe-mode leave'")


def record_crash(reason: str, now: float | None = None) -> dict[str, Any]:
    data = _load()
    safe, crashes = rule.crash((bool(data.get("safe")), tuple(data.get("crashes", []))), int(time.time() if now is None else now))
    atomic_write_json(path(), {"version": VERSION, "safe": safe, "crashes": list(crashes), "reason": reason})
    return status()


def leave() -> dict[str, Any]:
    safe, crashes = rule.leave((True, ()))
    atomic_write_json(path(), {"version": VERSION, "safe": safe, "crashes": list(crashes), "reason": None})
    return status()
