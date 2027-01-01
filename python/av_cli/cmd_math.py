"""Moved to `av_areas.research.command.maths`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.research.command import maths as _moved

sys.modules[__name__] = _moved
