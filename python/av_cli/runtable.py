"""Moved to `av_areas.runs.service.runtable`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.runs.service import runtable as _moved

sys.modules[__name__] = _moved
