"""Moved to `av_areas.evaluation.command.review`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.evaluation.command import review as _moved

sys.modules[__name__] = _moved
