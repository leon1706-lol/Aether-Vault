"""What every AV Driver command of the command line shares: whether the Driver is there, its failures as exit codes and
its answers as text or JSON."""
import importlib.util
import os
from pathlib import Path

import click

from av_areas.system.service.driver_common import PIP_COMMAND
from av_engine.exceptions import AetherVaultException

from . import output
from .core import fail



def driver_installed() -> bool:
    return importlib.util.find_spec("av_driver") is not None


def forget_cached_rights() -> None:
    """After a sign-out, lock or account removal: AV Driver's cache asks for proof again. Never blocks that command."""
    home = os.environ.get("AV_DRIVER_HOME") or str(Path.home() / ".aether-vault" / "driver")
    if not os.path.isfile(os.path.join(home, "cache", "index.sqlite")) or not driver_installed():
        return
    try:
        from av_driver import api

        api.forget_rights()
    except Exception as exc:  # a broken cache must not keep someone signed in
        click.echo(f"warning: AV Driver's cached rights could not be dropped: {exc}", err=True)


def require_driver():
    """The `av_driver.api` module, or exit 28 with the command that installs it."""
    if not driver_installed():
        fail(None, "driver_required", f"AV Driver is not installed.\n\nInstall it with:\n\n{PIP_COMMAND}\n(or: pip install aether-vault, which includes it)")
    from av_driver import api

    return api


def driver_error(error) -> None:
    """Map a Driver failure onto the published exit codes."""
    fail(None, error.code, str(error))


def guard(call):
    try:
        return call()
    except AetherVaultException as error:  # the Driver's storage errors carry a published code
        if not getattr(error, "code", None):
            raise
        driver_error(error)


def show(data, command: str, lines) -> None:
    if not output.finish(command, data):
        for line in lines:
            click.echo(line)
