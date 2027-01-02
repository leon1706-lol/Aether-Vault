"""Moved to `av_areas.accounts.server.support`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.accounts.server import support as _moved

sys.modules[__name__] = _moved
