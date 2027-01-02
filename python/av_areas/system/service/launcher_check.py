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


def stale_native_launcher(current_version: str, scripts_dir: str | Path | None = None,
                          run: Callable[..., object] | None = None) -> str | None:
    """The baked version of this interpreter's native `av` when it differs from `current_version`
    (such a launcher never finds a daemon and falls back to Python on every call: `pip install -e .`
    rebuilds it). None when it matches, is not a native launcher, or cannot be queried."""
    import json
    import subprocess

    base = Path(scripts_dir) if scripts_dir is not None else Path(sysconfig.get_path("scripts"))
    exe = next((p for p in (base / "av.exe", base / "av") if p.is_file()), None)
    if exe is None:
        return None
    try:
        done = (run or subprocess.run)([str(exe), "--av-launcher-info"], capture_output=True, text=True, timeout=5)
        baked = json.loads(done.stdout).get("version")
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return None
    return baked if isinstance(baked, str) and baked != current_version else None
