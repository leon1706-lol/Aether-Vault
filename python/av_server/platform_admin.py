"""Moved to `av_areas.accounts.server.platform_admin`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.accounts.server import platform_admin as _moved

sys.modules[__name__] = _moved
