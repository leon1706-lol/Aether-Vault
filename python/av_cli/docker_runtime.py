"""The Docker start-up of the local backend is in `av_areas.system.service.docker`; here the terminal is plugged into
it. This name is the one the command line and code written for 1.16 use."""
import sys

from av_areas.system.service import docker as _moved

from . import ui

_moved.ui = ui
sys.modules[__name__] = _moved
