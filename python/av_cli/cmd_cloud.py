"""Moved to `av_areas.accounts.command.cloud`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.accounts.command import cloud as _moved

sys.modules[__name__] = _moved
