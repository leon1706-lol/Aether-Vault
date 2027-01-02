"""Moved to `av_areas.system.service.graph`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.system.service import graph as _moved

sys.modules[__name__] = _moved
