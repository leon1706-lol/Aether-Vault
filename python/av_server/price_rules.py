"""Moved to `av_core.price_rules`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_core import price_rules as _moved

sys.modules[__name__] = _moved
