"""Moved to `av_integrations.remotes_io`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_integrations import remotes_io as _moved

sys.modules[__name__] = _moved
