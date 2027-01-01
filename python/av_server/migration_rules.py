"""Moved to `av_integrations.rules.organisation`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_integrations.rules import organisation as _moved

sys.modules[__name__] = _moved
