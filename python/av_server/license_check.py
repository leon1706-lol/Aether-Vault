"""Moved to `av_core.license_check`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_core import license_check as _moved

sys.modules[__name__] = _moved
