"""Moved to `av_areas.runs.command.card`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.runs.command import card as _moved

sys.modules[__name__] = _moved
