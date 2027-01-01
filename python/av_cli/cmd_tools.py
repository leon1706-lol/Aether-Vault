"""Moved to `av_areas.agents.command.tools`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.agents.command import tools as _moved

sys.modules[__name__] = _moved
