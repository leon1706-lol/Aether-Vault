"""`config.json`: limits, profile and settings; every value is validated before it is saved (Lean model: `DriverConfig`)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from av_driver.rules import tune
from av_driver.core.files import atomic_write_json, driver_home, read_versioned
from av_driver.errors import DriverError
from av_driver.rules import config as rules

VERSION = 1

# memory_cache_mb, disk_cache_gb, workers, requests, inflight_mb, prefetch_mb (0 = off), read-ahead, next shard
PROFILES: dict[str, dict[str, int]] = {
    "minimal": {"memory_cache_mb": 64, "disk_cache_gb": 2, "workers": 2, "requests": 4, "inflight_mb": 32, "prefetch_mb": 0},
    "balanced": {"memory_cache_mb": 256, "disk_cache_gb": 20, "workers": 8, "requests": 16, "inflight_mb": 128, "prefetch_mb": 64},
    "performance": {"memory_cache_mb": 2048, "disk_cache_gb": 200, "workers": 32, "requests": 64, "inflight_mb": 1024, "prefetch_mb": 512},
}
LIMIT_KEYS = ("memory_cache_mb", "disk_cache_gb", "workers", "requests", "inflight_mb", "prefetch_mb", "bandwidth_mbps", "min_free_gb")
# Upper bounds that keep a typo from becoming a runaway: a bigger value is refused, not clamped.
LIMIT_MAX = {"memory_cache_mb": 1 << 20, "disk_cache_gb": 1 << 20, "workers": 512, "requests": 4096, "inflight_mb": 1 << 20,
             "prefetch_mb": 1 << 20, "bandwidth_mbps": 1 << 20, "min_free_gb": 1 << 20}
SETTINGS: dict[str, tuple[type, Any, tuple[str, ...]]] = {
    "verify.limit": (str, "session", ("always", "session", "stamp", "tuned")),
    "cache.verify": (str, "session", ("always", "session", "stamp")),
    "cache.hot_copies": (bool, False, ()),
    "io.use_for_cli": (bool, False, ()),
    "start_at_login": (bool, False, ()),
    "fs.passthrough": (bool, False, ()),  # Linux, with CAP_SYS_ADMIN: the kernel reads whole cached files itself
    "core": (str, "auto", ("auto", "native", "python")),  # the compiled core or the Python one (`AV_DRIVER_CORE` wins)
    "cpu.affinity": (bool, False, ()),  # transfer threads stay on one cache group, background work on small cores
    "profile": (str, "balanced", ("minimal", "balanced", "performance", "custom")),
    # a tuned choice set by hand; "auto" leaves it to `av driver hardware --tune`
    "tune.hash_workers": (str, "auto", ("auto", "1", "2", "4", "8", "16", "32")),
    "tune.ungroup": (str, "auto", ("auto", "scalar", "sse2", "avx2", "neon")),
    "tune.read_block": (str, "auto", ("auto", "65536", "1048576", "8388608")),
    "tune.gpu_chunk": (str, "auto", ("auto", "4194304", "16777216", "67108864")),
}


def default_config() -> dict[str, Any]:
    return {"version": VERSION, "profile": "balanced", "limits": dict(PROFILES["balanced"]), "settings": {}}


def config_path() -> Path:
    return driver_home() / "config.json"


LIMIT_RANGES = {key: (1 if key in ("workers", "requests") else 0, high) for key, high in LIMIT_MAX.items()}


def _valid_limit(key: str, value: Any) -> int:
    if key not in LIMIT_KEYS:
        raise DriverError("validation", f"unknown limit '{key}'")
    if isinstance(value, bool) or not isinstance(value, int) or not rules.entry_ok(LIMIT_RANGES, key, value):
        low, high = LIMIT_RANGES[key]
        raise DriverError("validation", f"limit {key} must be a whole number from {low} to {high}")
    return value


def _valid_setting(key: str, value: Any) -> Any:
    if key not in SETTINGS:
        raise DriverError("validation", f"unknown setting '{key}'")
    kind, _, choices = SETTINGS[key]
    if kind is bool:
        if not isinstance(value, bool):
            raise DriverError("validation", f"setting {key} must be true or false")
    elif value not in choices:
        raise DriverError("validation", f"setting {key} must be one of {', '.join(choices)}")
    return value


def validate(config: dict[str, Any]) -> dict[str, Any]:
    """The config with every limit and setting checked. Unknown keys are refused, so they can never loosen a limit."""
    if not isinstance(config, dict):
        raise DriverError("validation", "the configuration must be an object")
    extra = set(config) - {"version", "profile", "limits", "settings"}
    if extra:
        raise DriverError("validation", f"unknown configuration key '{sorted(extra)[0]}'")
    profile = config.get("profile", "balanced")
    _valid_setting("profile", profile)
    limits = config.get("limits", {})
    settings = config.get("settings", {})
    if not isinstance(limits, dict) or not isinstance(settings, dict):
        raise DriverError("validation", "limits and settings must be objects")
    return {"version": VERSION, "profile": profile,
            "limits": {k: _valid_limit(k, v) for k, v in limits.items()},
            "settings": {k: _valid_setting(k, v) for k, v in settings.items()}}


def load() -> dict[str, Any]:
    """The saved configuration, or the defaults. A damaged file falls back to the defaults and is replaced on the next save."""
    data = read_versioned(config_path(), VERSION, default_config())
    try:
        return validate(data)
    except DriverError:
        return default_config()


def save(config: dict[str, Any]) -> dict[str, Any]:
    checked = validate(config)
    atomic_write_json(config_path(), checked)
    return checked


def effective_limits(config: dict[str, Any]) -> dict[str, int]:
    """The profile's values with the user's own limits on top."""
    base = dict(PROFILES.get(config["profile"], PROFILES["balanced"]))
    base.update(config["limits"])
    return base


def engine_workers(limits: dict[str, Any]) -> int:
    """Transfers that run at once: one worker makes one request at a time, so both limits apply."""
    return max(1, min(int(limits["workers"]), int(limits.get("requests", limits["workers"]))))


_LEVELS = ("stamp", "session", "always")  # weakest first, as in `rules/verifylevel`


def repeat_check(config: dict[str, Any]) -> tuple[str, str]:
    """How often cached bytes are checked again, and who decided it. `cache.verify` is what the user asks for and
    `verify.limit` the weakest level that may be used; only `tuned` or `stamp` there lets it go below once per start."""
    settings = effective_settings(config)
    asked = config["settings"].get("cache.verify")
    limit = str(settings["verify.limit"])
    opted_in = limit in ("tuned", "stamp")
    wanted = _LEVELS.index(str(asked)) if asked else (0 if opted_in else 1)
    level = _LEVELS[tune.verify_choice(wanted, _LEVELS.index(limit) if limit in _LEVELS else 0, 0, opted_in)]
    if level != (asked or "session"):
        return level, "verify.limit"
    return level, "cache.verify" if asked else "default"


def effective_settings(config: dict[str, Any]) -> dict[str, Any]:
    out = {key: spec[1] for key, spec in SETTINGS.items()}
    out.update(config["settings"])
    out["profile"] = config["profile"]
    return out


def configure(*, profile: str | None = None, sets: dict[str, str] | None = None) -> dict[str, Any]:
    """Apply `--profile` and `--set K=V` (strings from the command line) and save. Choosing a profile resets the
    custom limits; setting a limit by hand marks the profile `custom`."""
    config = load()
    if profile is not None:
        _valid_setting("profile", profile)
        if profile == "custom":
            config["profile"] = "custom"
        else:
            config.update(profile=profile, limits={})
    for key, raw in (sets or {}).items():
        if key in LIMIT_KEYS:
            try:
                value = int(raw)
            except ValueError:
                raise DriverError("validation", f"limit {key} must be a whole number") from None
            config["limits"][key] = _valid_limit(key, value)
            config["profile"] = "custom"
        elif key in SETTINGS:
            kind = SETTINGS[key][0]
            if kind is bool:
                if raw.lower() not in ("true", "false"):
                    raise DriverError("validation", f"setting {key} must be true or false")
                config["settings"][key] = raw.lower() == "true"
            elif key == "profile":
                return configure(profile=_valid_setting(key, raw), sets={k: v for k, v in (sets or {}).items() if k != key})
            else:
                config["settings"][key] = _valid_setting(key, raw)
        else:
            raise DriverError("validation", f"unknown limit or setting '{key}'")
    return save(config)
