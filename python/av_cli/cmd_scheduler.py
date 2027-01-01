"""Moved to `av_areas.sandbox.command.scheduler`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.sandbox.command import scheduler as _moved

sys.modules[__name__] = _moved
