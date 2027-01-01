"""Moved to `av_areas.research.command.lineage`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.research.command import lineage as _moved

sys.modules[__name__] = _moved
