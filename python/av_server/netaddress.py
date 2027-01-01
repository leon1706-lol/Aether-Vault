"""Moved to `av_core.netaddress`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_core import netaddress as _moved

sys.modules[__name__] = _moved
