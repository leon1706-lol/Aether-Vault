"""Moved to `av_areas.research.command.quant`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.research.command import quant as _moved

sys.modules[__name__] = _moved
