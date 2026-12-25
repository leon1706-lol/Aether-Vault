"""A very small process that exists only while something is mounted. Run by path (`python -I -S watchdog.py ...`) so that it
loads nothing but a few modules of the standard library.

It reads the runtime's heartbeat once a second. When the runtime is gone, or its heartbeat has not moved for eight checks, it
ends it and starts `av_driver.core.aftercrash`, which releases the mounts, so that no program waits on a dead folder."""
from __future__ import annotations

import os
import sys
import time

TYPE_CHECKING = False  # `typing` itself is not loaded: this process stays small
if TYPE_CHECKING:
    from collections.abc import Callable

CHECKS = 8
INTERVAL = 1.0


def alive(pid: int) -> bool:
    if sys.platform == "win32":  # pragma: no cover - the combined run is on Linux; the Driver tests cover it on Windows
        import ctypes

        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        kernel.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel.CloseHandle(handle)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def read_beat(path: str | os.PathLike[str]) -> tuple[int, int] | None:
    """(counter, mounts), or None when there is no readable heartbeat."""
    try:
        with open(path, "rb") as handle:
            counter, mounts = handle.read(64).split()
        return int(counter), int(mounts)
    except (OSError, ValueError):
        return None


def watch(pid: int, beat: str | os.PathLike[str], sleep: Callable[[float], None] = time.sleep,
          is_alive: Callable[[int], bool] = alive, interval: float = INTERVAL) -> str:
    """Returns "end" (nothing mounted any more) or "release" (the runtime is gone or hung)."""
    last: int | None = None
    mounts, unchanged = 1, 0
    while True:
        sleep(interval)
        now = read_beat(beat)
        if now is None or now[0] == last:
            unchanged += 1
        else:
            unchanged, (last, mounts) = 0, now
        # the same rule as av_driver.rules.safemode.watch, which this file cannot import
        if mounts == 0:
            return "end"
        if not is_alive(pid) or unchanged >= CHECKS:
            return "release"


def main(argv: list[str]) -> int:
    pid, beat, python = int(argv[1]), argv[2], argv[3]
    if watch(pid, beat) != "release":
        return 0
    hung = alive(pid)
    # said before anything is ended: whoever looks at the log sees why the folders are about to go
    print(f"watchdog: {time.strftime('%Y-%m-%d %H:%M:%S')} " +
          (f"no heartbeat from the runtime {pid} for {CHECKS * INTERVAL:.0f} s; ending it" if hung else f"the runtime {pid} is gone"),
          file=sys.stderr, flush=True)
    if hung:
        try:
            os.kill(pid, 9 if sys.platform != "win32" else 15)  # on Windows any signal ends the process
        except OSError:
            pass
    import subprocess

    return subprocess.call([python, "-m", "av_driver.core.aftercrash", "hung" if hung else "died"])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
