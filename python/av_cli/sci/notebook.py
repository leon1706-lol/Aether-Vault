"""Moved to `av_engine.sci.notebook`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_engine.sci import notebook as _moved

sys.modules[__name__] = _moved
