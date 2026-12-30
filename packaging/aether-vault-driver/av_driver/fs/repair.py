"""Re-checks the cache and the local repositories the Driver has mounted, slowly, and repairs what is damaged."""
from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from av_driver.core import faults
from av_driver.core.files import atomic_write_json, driver_home, read_versioned
from av_driver.rules import repair as rule
from av_sdk import storage

VERSION = 1
DUTY = 0.05  # of the time may be spent checking; the rest is waiting
_LOCK = threading.Lock()


def path() -> Path:
    return driver_home() / "repair.json"


def load() -> dict[str, Any]:
    data = read_versioned(path(), VERSION, {"version": VERSION})
    for key, default in (("on", True), ("last_pass", 0), ("repositories", []), ("report", None)):
        data.setdefault(key, default)
    return data


def _save(**changes: Any) -> dict[str, Any]:
    with _LOCK:
        data = {**load(), **changes, "version": VERSION}
        atomic_write_json(path(), data)
    return data


def set_on(on: bool) -> dict[str, Any]:
    _save(on=on)
    return status()


def remember(root: str) -> None:
    """A repository that was mounted is one that gets checked."""
    known = load()["repositories"]
    if root not in known:
        _save(repositories=[*known, root])


def status() -> dict[str, Any]:
    data = load()
    return {"on": bool(data["on"]), "last_pass": data["last_pass"] or None, "repositories": data["repositories"], "report": data["report"]}


def on_mains() -> bool:
    """False only when the PC says it runs on its battery."""
    if sys.platform == "win32":  # pragma: no cover - a battery cannot be had in a test; the other branch is measured
        import ctypes

        class Power(ctypes.Structure):
            _fields_ = [("line", ctypes.c_byte), ("rest", ctypes.c_byte * 11)]

        power = Power()
        return not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(power)) or power.line != 0
    return battery_free(Path("/sys/class/power_supply"))


def battery_free(supplies: Path) -> bool:
    mains = []
    for supply in supplies.glob("*"):
        try:
            if (supply / "type").read_text(encoding="ascii").strip() == "Mains":
                mains.append((supply / "online").read_text(encoding="ascii").strip() == "1")
        except OSError:
            continue
    return not mains or any(mains)


def from_neighbour(project_id: str, digest: str) -> Path | None:
    """A verified copy from a paired computer, when sharing is in use."""
    from av_driver.peer import source

    if not source.active():
        return None
    return source._neighbours.fetch(project_id, digest, source.scratch())


def run_pass(cache: Any = None, roots: list[str] | None = None, throttle: float = DUTY,
             cancelled: Callable[[], bool] | None = None, sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """One full check. `throttle` is the share of the time spent working (1 = as fast as possible, for a pass asked for)."""
    data = load()
    stopped = cancelled or (lambda: False)
    report: dict[str, Any] = {"checked": 0, "repaired": [], "lost": [], "cache": None, "started": time.time(), "complete": False}
    if cache is not None:
        report["cache"] = cache.verify_all(stopped)
    for root in data["repositories"] if roots is None else roots:
        try:
            repository = storage.open_repository(root)
        except storage.StorageError:
            continue  # it was moved or deleted
        damaged = []
        before = time.monotonic()
        for digest, sound in repository.check_objects():
            report["checked"] += 1
            if not sound:
                damaged.append(digest)
            spent = time.monotonic() - before
            if throttle < 1:
                sleep(spent * (1 - throttle) / throttle)
            before = time.monotonic()
            if stopped():
                return report
        users = repository.object_users(damaged) if damaged else {}
        for digest in damaged:
            spare = [cache.path_of(digest)] if cache is not None else []
            borrowed = None  # this computer's copy first, then a paired one, then the registry
            if not any(held.is_file() and storage.verify_file(held, digest) for held in spare):
                borrowed = from_neighbour(repository.project_id, digest)
                spare += [borrowed] if borrowed else []
            faults.point("repair.before-replace")
            found = repository.repair_object(digest, spare)
            faults.point("repair.after-replace")
            if borrowed:
                borrowed.unlink(missing_ok=True)
            report["repaired" if found else "lost"].append({"repository": str(root), "object": digest, "used_by": users.get(digest, [])})
    report["complete"] = True
    _save(last_pass=int(time.time()), report=report)
    return report


def due(now: float, busy: bool) -> bool:
    data = load()
    return rule.due(int(now), int(data["last_pass"]), bool(data["on"]), on_mains(), busy)
