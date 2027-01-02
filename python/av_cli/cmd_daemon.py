"""Moved to `av_areas.system.command.daemon`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.system.command import daemon as _moved

sys.modules[__name__] = _moved
