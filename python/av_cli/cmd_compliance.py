"""Moved to `av_areas.governance.command.compliance`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.governance.command import compliance as _moved

sys.modules[__name__] = _moved
