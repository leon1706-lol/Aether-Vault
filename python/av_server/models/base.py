"""Moved to `av_server.tablebase`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_server import tablebase as _moved

sys.modules[__name__] = _moved
