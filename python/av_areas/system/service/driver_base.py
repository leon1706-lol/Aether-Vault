"""Install, modules, on and off, settings, hardware, capabilities and the Driver's doctor."""
from __future__ import annotations

import subprocess
import sys

from av_core.errors import AVError
from av_engine.repo import find_repo_root

from .. import contracts
from .driver_common import PIP_COMMAND, api


def status(request: contracts.Nothing, context) -> dict:
    return {**api(context).status(), "installed": True}


def install_package(request: contracts.Nothing, context) -> dict:
    command = [sys.executable, "-m", "pip", "install", "aether-vault-driver>=1,<2"]
    result = subprocess.run(command, check=False)
    if result.returncode != 0:
        raise AVError("driver_required", f"pip could not install AV Driver (exit {result.returncode}). Try: {PIP_COMMAND}")
    return {"returncode": 0}


def install(request: contracts.Nothing, context) -> dict:
    return api(context).install()


def uninstall(request: contracts.DriverPurge, context) -> dict:
    return api(context).uninstall(purge_cache=request.purge_cache)


def enable(request: contracts.DriverModuleNames, context) -> dict:
    return api(context).enable(list(request.names) or None)


def disable(request: contracts.DriverModuleNames, context) -> dict:
    return api(context).disable(list(request.names) or None)


def modules(request: contracts.Nothing, context) -> dict:
    return {"modules": api(context).modules()}


def switch_off(request: contracts.DriverSwitchOff, context) -> dict:
    driver = api(context)
    data = driver.switch_off()
    if request.free_cache:
        data = {**data, "freed_bytes": driver.cache_clear()["freed_bytes"]}
    return data


def switch_on(request: contracts.Nothing, context) -> dict:
    return api(context).switch_on()


def start(request: contracts.Nothing, context) -> dict:
    return api(context).start()


def stop(request: contracts.Nothing, context) -> dict:
    return api(context).stop()


def restart(request: contracts.Nothing, context) -> dict:
    return api(context).restart()


def logs(request: contracts.DriverLogLines, context) -> dict:
    return {"lines": api(context).logs(request.lines)}


def configuration(request: contracts.Nothing, context) -> dict:
    return api(context).status()


def configure(request: contracts.DriverSettings, context) -> dict:
    return api(context).configure(profile=request.profile, sets=request.sets)


def hardware(request: contracts.Nothing, context) -> dict:
    return api(context).hardware(tune=False)


def tune_hardware(request: contracts.Nothing, context) -> dict:
    return api(context).hardware(tune=True)


def learning(request: contracts.Nothing, context) -> dict:
    return api(context).learning("status")


def set_learning(request: contracts.DriverLearning, context) -> dict:
    return api(context).learning(request.action)


def capabilities(request: contracts.Nothing, context) -> dict:
    from av_engine import editions

    from .capabilities import remote_driver_block, remote_layer, repository_layer

    driver = api(context)
    repo_root = find_repo_root()
    repository = repository_layer(repo_root)
    remote = None
    layer = remote_layer(repo_root)
    if layer is not None and layer["status"] == "reachable":
        remote = remote_driver_block(layer["url"])
    return driver.capabilities(editions.current(), None if repository is None else repository["compatible"], remote)


def _doctor(context, fix: bool) -> dict:
    from av_engine.fsutil import get_version

    from .capabilities import remote_driver_block, remote_layer, repository_layer

    driver = api(context)
    repo_root = find_repo_root()
    remote = remote_layer(repo_root)
    seen = {"repository": repository_layer(repo_root), "remote": remote, "lite_version": get_version()}
    if remote is not None and remote["status"] == "reachable":
        seen["remote"] = {**remote, "driver": remote_driver_block(remote["url"])}
    return driver.doctor(seen, fix=fix)


def doctor(request: contracts.Nothing, context) -> dict:
    return _doctor(context, False)


def doctor_fix(request: contracts.Nothing, context) -> dict:
    return _doctor(context, True)
