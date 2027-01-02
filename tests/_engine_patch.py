"""Replace a name the engine uses wherever it is bound. The vault's code lives in `av_engine`; modules import each
other's functions by name and `av_cli.core` offers them too, so patching only one of those would test nothing."""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[1] / "python" / "av_engine"


def patch_engine(patcher, name: str, value) -> None:
    for path in ENGINE.glob("*.py"):
        if path.stem != "__init__":
            importlib.import_module(f"av_engine.{path.stem}")
    core = importlib.import_module("av_cli.core")
    original = getattr(core, name, None)
    done: set[int] = set()
    for module_name, module in list(sys.modules.items()):
        short = module_name.removeprefix("python.")
        if module is None or not short.startswith(("av_engine.", "av_cli.", "av_areas.")) or id(module) in done:
            continue
        done.add(id(module))
        if name not in vars(module):
            continue
        # a command module's binding is replaced only when it is the same function, not a namesake
        if short.startswith("av_engine.") or short == "av_cli.core" or (callable(original) and vars(module)[name] is original):
            patcher.setattr(module, name, value)
