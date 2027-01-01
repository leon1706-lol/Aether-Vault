"""Moved to `av_engine.gguf_header`. This name stays so that code written for 1.16 keeps working."""
import sys

from av_engine import gguf_header as _moved

sys.modules[__name__] = _moved
