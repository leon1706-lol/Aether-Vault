"""Moved to `av_areas.accounts.command.auth`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.accounts.command import auth as _moved

sys.modules[__name__] = _moved
