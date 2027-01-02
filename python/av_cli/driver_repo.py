"""Moved to `av_sdk.driver_repo`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_sdk import driver_repo as _moved

sys.modules[__name__] = _moved
