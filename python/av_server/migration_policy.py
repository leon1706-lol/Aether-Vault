"""Moved to `av_integrations.rules.company`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_integrations.rules import company as _moved

sys.modules[__name__] = _moved
