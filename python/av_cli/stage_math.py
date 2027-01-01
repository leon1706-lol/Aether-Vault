"""Moved to `av_engine.stage_math`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_engine import stage_math as _moved

sys.modules[__name__] = _moved
