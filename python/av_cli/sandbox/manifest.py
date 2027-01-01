"""Moved to `av_areas.agents.service.manifest`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.agents.service import manifest as _moved

sys.modules[__name__] = _moved
