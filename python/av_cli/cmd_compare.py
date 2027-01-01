"""Moved to `av_areas.runs.command.compare`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.runs.command import compare as _moved

sys.modules[__name__] = _moved
