"""Run by the watchdog after the runtime died or hung: record the crash, release the mounts it left behind, clear its files."""
from __future__ import annotations

import sys

from av_driver.core import runtime, safemode
from av_driver.fs import manager


def main(argv: list[str]) -> int:
    how = argv[1] if len(argv) > 1 else "died"
    state = safemode.record_crash(f"the runtime {how} while something was mounted")
    released = manager.release_stale()
    runtime.clear_files()
    print(f"watchdog: the runtime {how}; released {len(released)} mount(s); safe mode {'on' if state['safe'] else 'off'}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
