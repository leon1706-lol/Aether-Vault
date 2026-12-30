"""`python isolated.py MODULE ARGS`: `python -m` without the current folder on the import path. AV starts its own
processes from project folders, whose files must never be imported."""
from __future__ import annotations

import os
import sys


def main() -> None:
    here = os.path.dirname(os.path.abspath(__file__))
    if sys.path and sys.path[0] == here:  # running a script puts its folder first
        del sys.path[0]
    sys.path.append(os.path.dirname(here))  # this installation, also when it is not on the path by itself
    import runpy

    runpy.run_module(sys.argv.pop(1), run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    main()
