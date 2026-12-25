"""`state.json`: installed, active, switched off. The desktop app reads only this file, so it never has to start anything
(Lean model: `DriverLifecycle`)."""
from __future__ import annotations

import os
from pathlib import Path
import time
from typing import Any

from av_driver.core import modules as catalogue
from av_driver.core.files import atomic_write_json, driver_home, read_versioned
from av_driver.errors import DriverError
from av_driver.rules import lifecycle

VERSION = 1


def state_path() -> Path:
    return driver_home() / "state.json"


def _default() -> dict[str, Any]:
    """With no state file yet: this code runs, so the package is installed, and nobody has enabled it."""
    return {"version": VERSION, "phase": lifecycle.INACTIVE, "off": False, "modules": [], "previous_modules": [], "changed": 0}


def load() -> dict[str, Any]:
    return {**_default(), **read_versioned(state_path(), VERSION, _default())}


def _save(state: dict[str, Any]) -> dict[str, Any]:
    state = {**state, "version": VERSION, "changed": time.time()}
    atomic_write_json(state_path(), state)
    return state


def _apply(state: dict[str, Any], event: str) -> dict[str, Any]:
    """Run one lifecycle event through the proven rule; `running` is not stored here (the runtime's pid file says it)."""
    phase, _running, off = lifecycle.step((state["phase"], False, state["off"]), event)
    return {**state, "phase": phase, "off": off}


def install() -> dict[str, Any]:
    return _save(_apply(load(), "install"))


def uninstall() -> dict[str, Any]:
    state = _apply(load(), "uninstall")
    state.update(modules=[], previous_modules=[])
    return _save(state)


def enable(names: list[str] | None = None) -> dict[str, Any]:
    """Enable modules. Without names, the default set. Needs the Driver to be installed; works while switched off, but
    nothing starts until `on`."""
    state = load()
    if state["phase"] == lifecycle.NOT_INSTALLED:
        state = _apply(state, "install")
    try:
        wanted = catalogue.closure(list(names) if names else list(catalogue.DEFAULT_ENABLED))
    except KeyError as unknown:
        raise DriverError("validation", f"unknown module {unknown}; see 'av driver modules'") from None
    state = _apply(state, "enable")
    state["modules"] = [m for m in catalogue.MODULES if m in set(state["modules"]) | set(wanted)]
    return _save(state)


def disable(names: list[str] | None = None) -> dict[str, Any]:
    """Disable the named modules, or the whole Driver without names. Required modules cannot be switched off alone."""
    state = load()
    if not names:
        state = _apply(state, "disable")
        state["modules"] = []
        return _save(state)
    for name in names:
        if name not in catalogue.MODULES:
            raise DriverError("validation", f"unknown module '{name}'; see 'av driver modules'")
        if catalogue.MODULES[name].required:
            raise DriverError("validation", f"module '{name}' is required; use 'av driver disable' to turn everything off")
        users = catalogue.dependents(name, state["modules"])
        if users:
            raise DriverError("validation", f"module '{name}' is needed by {', '.join(users)}; disable those first")
    state["modules"] = [m for m in state["modules"] if m not in names]
    return _save(state)


def switch_off() -> dict[str, Any]:
    state = load()
    state["previous_modules"] = list(state["modules"])
    return _save(_apply(state, "switch_off"))


def switch_on() -> dict[str, Any]:
    return _save(_apply(load(), "switch_on"))


def may_start(state: dict[str, Any] | None = None) -> bool:
    """The only gate that lets the runtime start: active and not switched off. `AV_DRIVER=off` closes it from outside."""
    if os.environ.get("AV_DRIVER", "").lower() == "off":
        return False
    state = state or load()
    return lifecycle.may_start((state["phase"], False, state["off"]))


def summary(state: dict[str, Any] | None = None) -> dict[str, Any]:
    state = state or load()
    text = {"not_installed": "not installed", "inactive": "installed, inactive", "active": "active"}[state["phase"]]
    if state["phase"] != lifecycle.NOT_INSTALLED and state["off"]:
        text = "switched off"
    return {"phase": state["phase"], "state": text, "off": state["off"], "modules": list(state["modules"]), "may_start": may_start(state)}
