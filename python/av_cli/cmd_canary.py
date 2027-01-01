"""Moved to `av_areas.evaluation.command.canary`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.evaluation.command import canary as _moved

sys.modules[__name__] = _moved
