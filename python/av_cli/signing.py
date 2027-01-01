"""Moved to `av_core.signing`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_core import signing as _moved

sys.modules[__name__] = _moved
