"""Where verified pieces are kept for one mount or one opened address: the shared cache, or, with the cache module switched
off, a folder of its own that is deleted when the mount or address is closed."""
from __future__ import annotations

import os
import shutil
import sqlite3
from collections.abc import Callable
from typing import Any

from av_driver.cache.store import Cache
from av_driver.core import state as state_mod
from av_driver.core.files import driver_home
from av_driver.errors import DriverError


def open_area(owner: str, **options: Any) -> tuple[Cache, Callable[[], None]]:
    """(cache, close). `options` are those of `Cache`. `close` must be called once."""
    modules = state_mod.load()["modules"]
    if not modules or "cache" in modules:  # no module list: the library is used without the lifecycle
        shared = Cache(driver_home() / "cache", **options)
        return shared, shared.close
    folder = driver_home() / "tmp" / f"{os.getpid()}-{owner}"
    cache = Cache(folder, **options)

    def close() -> None:
        cache.close()
        shutil.rmtree(folder, ignore_errors=True)

    return cache, close


def sweep_store(alive: Callable[[int], bool]) -> list[str]:
    """Removes what killed processes left in the shared cache. A damaged cache must not stop the caller."""
    root = driver_home() / "cache"
    if not (root / "objects").is_dir():
        return []
    try:
        cache = Cache(root, budget_bytes=1 << 62)  # no budget: nothing else is dropped
        try:
            return cache.sweep(alive)
        finally:
            cache.close()
    except (OSError, sqlite3.Error, DriverError):
        return []


def sweep(alive: Callable[[int], bool]) -> list[str]:
    """Removes the areas of processes that have died. Returns their names."""
    removed = []
    for folder in (driver_home() / "tmp").glob("*-*"):
        owner = folder.name.partition("-")[0]
        if owner.isdigit() and not alive(int(owner)):
            shutil.rmtree(folder, ignore_errors=True)
            removed.append(folder.name)
    return removed
