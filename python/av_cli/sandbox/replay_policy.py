"""Moved to `av_areas.sandbox.service.replay_policy`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.sandbox.service import replay_policy as _moved

sys.modules[__name__] = _moved
