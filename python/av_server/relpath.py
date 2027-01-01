"""Moved to `av_core.relpath`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_core import relpath as _moved

sys.modules[__name__] = _moved
