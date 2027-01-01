"""Moved to `av_areas.integrations.command.plugin`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.integrations.command import plugin as _moved

sys.modules[__name__] = _moved
