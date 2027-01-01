"""Moved to `av_areas.accounts.service.owner_key`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_areas.accounts.service import owner_key as _moved

sys.modules[__name__] = _moved
