"""Moved to `av_areas.accounts.server.licenses`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.accounts.server import licenses as _moved

sys.modules[__name__] = _moved
