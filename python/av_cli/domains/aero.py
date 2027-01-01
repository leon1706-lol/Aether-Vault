"""Moved to `av_areas.research.service.aero`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.research.service import aero as _moved

sys.modules[__name__] = _moved
