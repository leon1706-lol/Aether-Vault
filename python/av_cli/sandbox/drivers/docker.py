"""Moved to `av_areas.sandbox.adapters.docker`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.sandbox.adapters import docker as _moved

sys.modules[__name__] = _moved
