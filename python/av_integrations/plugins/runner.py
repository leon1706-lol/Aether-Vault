"""The child side: `python -I runner.py FOLDER SDK_FOLDER MODULE`. Run by path, so it imports nothing of AV."""
from __future__ import annotations

import runpy
import sys


def main(argv: list[str]) -> None:
    folder, sdk, module = argv
    sys.path[:0] = [folder, sdk]
    sys.argv = [module]
    runpy.run_module(module, run_name="__main__", alter_sys=True)


if __name__ == "__main__":  # pragma: no cover - runs in the plugin's own process, covered by what it answers
    main(sys.argv[1:])
