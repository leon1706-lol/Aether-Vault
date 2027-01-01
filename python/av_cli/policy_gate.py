"""Moved to `av_areas.evaluation.rules`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.evaluation import rules as _moved

sys.modules[__name__] = _moved
