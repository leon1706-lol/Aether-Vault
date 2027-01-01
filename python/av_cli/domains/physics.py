"""Moved to `av_areas.research.service.physics`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.research.service import physics as _moved

sys.modules[__name__] = _moved
