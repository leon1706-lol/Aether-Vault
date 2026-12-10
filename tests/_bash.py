"""A bash that actually runs scripts. On Windows `bash` on PATH is often the WSL stub in
System32, which exits non-zero when no distro is installed; Git Bash is preferred."""
from __future__ import annotations

import os
import shutil
import subprocess

_GIT_BASH = (r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files (x86)\Git\bin\bash.exe")


def _works(path: str) -> bool:
    try:
        out = subprocess.run([path, "-c", "echo ok"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return False
    return out.returncode == 0 and out.stdout.strip() == "ok"


def real_bash() -> str | None:
    """Path of a working bash, or None (callers skip with a reason)."""
    candidates = [p for p in _GIT_BASH if os.path.isfile(p)]
    found = shutil.which("bash")
    if found and "system32" not in found.lower():
        candidates.append(found)
    return next((c for c in candidates if _works(c)), None)
