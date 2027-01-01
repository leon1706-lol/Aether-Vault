"""Moved to `av_core.sealing`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_core import sealing as _moved

sys.modules[__name__] = _moved
