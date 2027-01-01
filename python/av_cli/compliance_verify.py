"""Moved to `av_areas.governance.service.pack`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.governance.service import pack as _moved

sys.modules[__name__] = _moved
