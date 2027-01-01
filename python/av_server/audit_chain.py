"""Moved to `av_core.audit_chain`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_core import audit_chain as _moved

sys.modules[__name__] = _moved
