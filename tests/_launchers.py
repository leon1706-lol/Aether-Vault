"""Finds the `av` launchers that belong to the interpreter running the tests.

`shutil.which` on a bare PATH can return an `av`/`av-native` installed for a different
Python (no `av_cli` there), which made launcher tests fail on this workstation.
"""
from __future__ import annotations

import os
import sys
import sysconfig
from pathlib import Path


def interpreter_script(name: str) -> str | None:
    """`name` (with `.exe` on Windows) from this interpreter's scripts dir, or None."""
    candidates = {sysconfig.get_path("scripts"), str(Path(sys.executable).parent)}
    for folder in candidates:
        for suffix in (".exe", "") if os.name == "nt" else ("",):
            path = Path(folder) / (name + suffix)
            if path.is_file():
                return str(path)
    return None
