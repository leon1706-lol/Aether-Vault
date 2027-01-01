"""Moved to `av_areas.runs.service.savings`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.runs.service import savings as _moved

sys.modules[__name__] = _moved
