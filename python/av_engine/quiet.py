"""Quiet mode (AV Lite, works without AV Driver). The setting is one small file; what counts as a trigger is looked up only
by a process of ours that is already running. Nothing is logged, not even program names."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from av_engine import fsutil
from av_engine import quiet_rules

LOW_MEMORY_MB = 1024
_last = 0  # when this process last saw a trigger


def path() -> Path:
    return fsutil.USER_CONFIG_DIR / "quiet.json"


def load() -> dict:
    try:
        found = json.loads(path().read_bytes().decode("utf-8"))
        mode, until = found.get("mode"), int(found.get("until") or 0)
        programs = [str(p) for p in found.get("programs") or []]
    except (OSError, ValueError, TypeError, AttributeError):
        mode, until, programs = None, 0, []
    return {"mode": mode if mode in (quiet_rules.ON, quiet_rules.OFF) else quiet_rules.AUTO, "until": until, "programs": programs}


def save(settings: dict) -> None:
    path().parent.mkdir(parents=True, exist_ok=True)
    partial = path().with_suffix(".new")
    partial.write_bytes(json.dumps({"version": 1, **settings}).encode("utf-8"))
    os.replace(partial, path())


def _full_screen() -> bool:
    """Windows says a full-screen game, presentation or exclusive program is in front. Other systems: not asked."""
    if sys.platform != "win32":
        return False
    import ctypes  # pragma: no cover - the combined run is on Linux; test_quiet covers it on Windows

    state = ctypes.c_int()  # pragma: no cover
    if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) != 0:  # pragma: no cover
        return False
    return state.value in (2, 3, 4)  # pragma: no cover - busy, full-screen Direct3D, presentation


def running_programs(proc: Path = Path("/proc")) -> set[str]:
    """The names of running programs, lower case. Only asked when the user listed some."""
    if sys.platform == "win32":  # pragma: no cover - the combined run is on Linux; test_quiet covers it on Windows
        import subprocess

        done = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True, errors="replace",
                              timeout=20, check=False, creationflags=0x08000000)  # no window
        return {line.split('","')[0].strip('"').lower() for line in done.stdout.splitlines() if line.startswith('"')}
    names = set()
    for entry in proc.glob("[0-9]*/comm"):
        try:
            names.add(entry.read_text(encoding="utf-8", errors="replace").strip().lower())
        except OSError:  # the program ended meanwhile
            continue
    return names


def on_battery(supplies: Path = Path("/sys/class/power_supply")) -> bool:
    if sys.platform == "win32":  # pragma: no cover - a battery cannot be had in a test
        import ctypes

        status = (ctypes.c_byte * 12)()
        return bool(ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status))) and status[0] == 0
    mains = []
    for supply in supplies.glob("*"):
        try:
            if (supply / "type").read_text(encoding="ascii").strip() == "Mains":
                mains.append((supply / "online").read_text(encoding="ascii").strip() == "1")
        except OSError:
            continue
    return bool(mains) and not any(mains)


def signals(programs: list[str]) -> list[str]:
    """Why quiet would be wanted now, in plain words."""
    from av_engine import sysres

    found = []
    if _full_screen():
        found.append("a full-screen program")
    if programs and running_programs() & {p.lower() for p in programs}:
        found.append("a program from your list")
    free = sysres.available_mb()
    if free is not None and free < LOW_MEMORY_MB:
        found.append("little free memory")
    if on_battery():
        found.append("running on battery")
    return found


def status(now: int | None = None) -> dict:
    """{"active", "mode", "until", "programs", "reasons"}. AV_QUIET=on|off overrides (tests, scripts)."""
    global _last
    settings = load()
    now = int(time.time()) if now is None else now
    mode = quiet_rules.effective(settings["mode"], settings["until"], now)
    override = os.environ.get("AV_QUIET", "").lower()
    if override in ("on", "off"):
        return {**settings, "mode": mode, "active": override == "on", "reasons": ["AV_QUIET"] if override == "on" else []}
    reasons = signals(settings["programs"]) if mode == quiet_rules.AUTO else []
    _last = quiet_rules.seen(bool(reasons), now, _last)
    active = quiet_rules.quiet(settings["mode"], settings["until"], now, bool(reasons), _last)
    return {**settings, "mode": mode, "until": settings["until"] if mode == quiet_rules.ON else 0, "active": active,
            "reasons": reasons if active else []}


def active() -> bool:
    return bool(status()["active"])
