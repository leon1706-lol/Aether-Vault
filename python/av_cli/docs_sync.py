"""Moved to `av_areas.system.service.docs_sync`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.system.service import docs_sync as _moved

sys.modules[__name__] = _moved
