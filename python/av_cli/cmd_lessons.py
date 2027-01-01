"""Moved to `av_areas.agents.command.lessons`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.agents.command import lessons as _moved

sys.modules[__name__] = _moved
