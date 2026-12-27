"""What can be wrong with one module, for `av driver doctor`. Each function returns sentences; empty means fine."""
from __future__ import annotations

import shutil


def cache() -> list[str]:
    from av_driver import api

    try:
        api.open_cache().stats()
    except Exception as error:  # a damaged or unwritable cache, whatever raised it
        return [f"the cache cannot be opened: {error}"]
    return []


def filesystem() -> list[str]:
    from av_driver import api

    return [] if any(api.filesystem_drivers().values()) else ["no filesystem driver is installed: av driver install --filesystem"]


def graphics() -> list[str]:
    from av_driver.accel import probe

    return [] if any(found["available"] for found in probe.cards().values()) else ["no supported graphics card is usable: loading runs on the processor"]


def containers() -> list[str]:
    return [] if shutil.which("docker") or shutil.which("podman") else ["neither docker nor podman is on this machine"]


def kernel() -> list[str]:
    from av_driver import kernel as module

    return [] if module.status().get("loaded") else ["no kernel module is loaded: av driver kernel status"]
