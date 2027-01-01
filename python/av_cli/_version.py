"""Moved to `av_core._version` (setuptools-scm writes it at every build). This name stays for code written for 1.16."""
import sys

from av_core import _version as _moved

sys.modules[__name__] = _moved
