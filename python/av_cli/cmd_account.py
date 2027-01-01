"""Moved to `av_areas.accounts.command.account`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.accounts.command import account as _moved

sys.modules[__name__] = _moved
