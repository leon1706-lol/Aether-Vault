"""The dashboard in the browser: the local backend, started if it is not running."""
from __future__ import annotations

from . import docker
from .. import contracts


def start(request: contracts.OpenWebui, context) -> dict:
    """`context.extra["source_root"]()` is the checkout or install the compose file comes from."""
    result = docker.ensure_local_backend_running(context.extra["source_root"](), open_browser=True,
                                                 rebuild=request.rebuild)
    return {"success": result.success, "already_running": result.already_running, "backend_url": result.backend_url}
