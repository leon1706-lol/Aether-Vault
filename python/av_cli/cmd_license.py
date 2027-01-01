"""Moved to `av_areas.accounts.command.license`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.accounts.command import license as _moved

sys.modules[__name__] = _moved
