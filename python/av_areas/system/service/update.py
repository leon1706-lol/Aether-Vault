"""A newer release of av itself, or of the local backend's images.

Asking PyPI is the command line's (`av_cli.update_check`); the frame gives it as `context.extra["updates"]`."""
from __future__ import annotations

import subprocess
import sys

from av_core.errors import AVError

from .. import contracts


def _updates(context):
    updates = context.extra.get("updates")
    if updates is None:
        raise AVError("validation", "releases are looked up by the command line: run `av update`")
    return updates


def check(request: contracts.Nothing, context) -> dict:
    """`found` is None when PyPI could not be reached."""
    return {"found": _updates(context).check_for_update(force=True)}


def versions(request: contracts.Nothing, context) -> dict:
    return {"versions": _updates(context).list_versions()}


def set_auto_update(request: contracts.AutoUpdate, context) -> dict:
    updates = _updates(context)
    config = updates.load_user_config()
    config["auto_update"] = request.enabled
    updates.save_user_config(config)
    return {"auto_update": request.enabled}


def upgrade_package(request: contracts.Nothing, context) -> dict:
    package = _updates(context).package_name()
    subprocess.run([sys.executable, "-m", "pip", "install", "--upgrade", package])
    return {"package": package}


def check_backend(request: contracts.BackendSource, context) -> dict:
    """Pulls the newest published backend images and says whether they differ from the ones in use."""
    from . import docker

    return {"result": docker.check_for_docker_update(request.source_root)}


def restart_backend(request: contracts.BackendRestart, context) -> dict:
    """Restarts the backend on the new images; the old ones go only once the new containers run."""
    from . import docker

    compose_file, _ = docker.resolve_compose_file(request.source_root)
    for service in docker.RELEASE_IMAGES:
        docker.restart_service(compose_file, service)
    docker.remove_old_images(request.old_image_ids)
    return {"restarted": True}
