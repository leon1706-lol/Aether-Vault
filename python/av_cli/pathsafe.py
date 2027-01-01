"""Moved to `av_engine.pathsafe`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_engine import pathsafe as _moved

sys.modules[__name__] = _moved
