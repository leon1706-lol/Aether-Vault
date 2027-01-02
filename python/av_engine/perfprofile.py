"""Machine performance profiles (V1.8.0): the lowest-precedence defaults for the threading
and staging knobs. Order everywhere is flag > env var > `.av/config` > profile > built-in
default, so a profile only fills in what nothing else decided.

A profile applies only when chosen -- `AV_PROFILE=<name>` or `profile` in
`~/.aether-vault/config.json` (`av hardware profile --set`). `av hardware show` recommends
one; nothing switches silently. A key a profile leaves out keeps the caller's own default.

Stdlib only at module scope: `core.py` reads this on `add`/`status` hot paths, and
`tests/test_import_graph.py` pins what those paths may load.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

PROFILE_NAMES = ("default", "lowmem", "workstation")

#: `default` is empty on purpose: every caller's own built-in default is the reference.
#: `workstation` targets 16C/32T + 32 GB (the Ryzen 9 9950X3D / RTX 5080 box): hashing is
#: memory-bandwidth-bound, so the pools grow to the logical core count, not past it.
PROFILES: dict[str, dict] = {
    "default": {},
    "lowmem": {
        "threads": 2, "native_threads_max": 4, "python_pool_max": 2,
        "stage_workers_max": 2, "stage_buffer_mb": 8, "test_workers": 1, "device": "cpu",
    },
    "workstation": {
        "threads": 0, "native_threads_max": 32, "python_pool_max": 16,
        "stage_workers_max": 16, "stage_buffer_mb": 128, "test_workers": "auto", "device": "auto",
    },
}

_cache: dict[str, str] = {}


def _config_path() -> Path:
    from av_engine.fsutil import USER_CONFIG_DIR

    return USER_CONFIG_DIR / "config.json"


def active_profile_name() -> str:
    """`AV_PROFILE` > `profile` in the user config > `default`. An unknown name is ignored
    (a typo must not change behaviour), and the answer is read once per process."""
    if "name" in _cache:
        return _cache["name"]
    name = os.environ.get("AV_PROFILE", "").strip().lower()
    if name not in PROFILE_NAMES:
        name = ""
        try:
            raw = json.loads(_config_path().read_text(encoding="utf-8")).get("profile")
        except (OSError, ValueError, AttributeError):
            raw = None
        if isinstance(raw, str) and raw.strip().lower() in PROFILE_NAMES:
            name = raw.strip().lower()
    _cache["name"] = name or "default"
    return _cache["name"]


def profile_value(key: str, default=None):
    """The active profile's value for `key`, or `default` when the profile leaves it out."""
    return PROFILES[active_profile_name()].get(key, default)


def reset_cache() -> None:
    _cache.clear()


def set_profile(name: str) -> Path:
    """Writes `profile` into the user config (other keys kept); returns the config path."""
    from av_engine.fsutil import atomic_write_json

    if name not in PROFILE_NAMES:
        raise ValueError(f"unknown profile {name!r}: choose one of {', '.join(PROFILE_NAMES)}")
    path = _config_path()
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(cfg, dict):
            cfg = {}
    except (OSError, ValueError):
        cfg = {}
    cfg["profile"] = name
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, cfg)
    reset_cache()
    return path


def test_workers(value: str | None) -> int:
    """`--workers` > the active profile's `test_workers` > 1. `auto` is min(physical cores, RAM GB // 2): every worker
    imports numpy/torch, so cores alone would over-commit RAM."""
    if value is None:
        value = profile_value("test_workers", 1)
    if str(value).strip().lower() == "auto":
        from av_engine import machine

        cores = machine.cpu_facts()["physical"]
        ram = machine.total_ram_gb()
        return max(1, min(cores, int(ram // 2)) if ram else cores)
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{value!r} is not a number or 'auto'") from None
    if n < 1:
        raise ValueError("must be 1 or more")
    return n
