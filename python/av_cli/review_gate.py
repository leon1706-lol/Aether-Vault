"""Moved to `av_core.review_gate`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_core import review_gate as _moved

sys.modules[__name__] = _moved
