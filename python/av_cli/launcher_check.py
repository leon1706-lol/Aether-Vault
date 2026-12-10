"""Detects an `av`/`av-native` on PATH that belongs to a different Python than the running CLI.

A stale launcher from another interpreter (user-site install, old venv) shadows the real
one and dies with "No module named av_cli", which looks like a broken install.
"""
from __future__ import annotations

import os
import shutil
import sys
import sysconfig
from collections.abc import Callable
from pathlib import Path

LAUNCHER_NAMES = ("av", "av-native")


def _norm(path: str | Path) -> str:
    return os.path.normcase(os.path.realpath(str(path)))


def own_script_dirs() -> set[str]:
    """Scripts directories of the interpreter running this CLI."""
    return {_norm(sysconfig.get_path("scripts")), _norm(Path(sys.executable).parent)}


def foreign_launchers(which: Callable[[str], str | None] = shutil.which,
                      own_dirs: set[str] | None = None) -> list[str]:
    """PATH hits for `av`/`av-native` that live outside this interpreter's scripts dirs."""
    own = own_script_dirs() if own_dirs is None else own_dirs
    found = []
    for name in LAUNCHER_NAMES:
        hit = which(name)
        if hit and _norm(Path(hit).parent) not in own:
            found.append(hit)
    return found
