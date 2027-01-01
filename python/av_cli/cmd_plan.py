"""Moved to `av_areas.agents.command.plan`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.agents.command import plan as _moved

sys.modules[__name__] = _moved
