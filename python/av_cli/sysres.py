"""Moved to `av_engine.sysres`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_engine import sysres as _moved

sys.modules[__name__] = _moved
