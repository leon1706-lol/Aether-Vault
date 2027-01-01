"""Moved to `av_areas.sandbox.adapters.slurm`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.sandbox.adapters import slurm as _moved

sys.modules[__name__] = _moved
