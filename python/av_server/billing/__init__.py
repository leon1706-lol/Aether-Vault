"""Moved to `av_areas.accounts.server.billing`. This name stays so that code written for 1.16 keeps working."""
import importlib
import sys

from av_areas.accounts.server import billing as _moved

for _name in ("base", "fake", "paddle", "programs", "routes", "service", "stripe", ):
    sys.modules[f"{__name__}.{_name}"] = importlib.import_module(f"{_moved.__name__}.{_name}")
sys.modules[__name__] = _moved
