"""Moved to `av_engine.sci`. This name stays so that code written for 1.16 keeps working."""
import importlib
import sys

from av_engine import sci as _moved

# Without this the old submodule names would load second copies through the new package's folder.
for _name in ("arrays", "device", "formats", "notebook", "units"):
    sys.modules[f"{__name__}.{_name}"] = importlib.import_module(f"{_moved.__name__}.{_name}")
sys.modules[__name__] = _moved
