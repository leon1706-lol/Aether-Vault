"""Moved to `av_areas.accounts.server.launch_check`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.accounts.server import launch_check as _moved

sys.modules[__name__] = _moved
