"""Moved to `av_engine.blocklist`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_engine import blocklist as _moved

sys.modules[__name__] = _moved
