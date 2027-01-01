"""Moved to `av_areas.accounts.command.tenant`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.accounts.command import tenant as _moved

sys.modules[__name__] = _moved
