"""Moved to `av_areas.governance.command.audit`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.governance.command import audit as _moved

sys.modules[__name__] = _moved
