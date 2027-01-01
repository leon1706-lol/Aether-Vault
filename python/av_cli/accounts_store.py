"""Moved to `av_engine.accounts_store`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_engine import accounts_store as _moved

sys.modules[__name__] = _moved
