"""Moved to `av_engine.daemon_protocol`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_engine import daemon_protocol as _moved

sys.modules[__name__] = _moved
