"""The terminal of the Docker start-up: importing this plugs `ui` into the service in the area `system`, which says nothing
on its own. The module it gives is that service."""
from __future__ import annotations

import sys

from av_areas.system.service import docker as _service

from . import ui

_service.ui = ui
sys.modules[__name__] = _service
