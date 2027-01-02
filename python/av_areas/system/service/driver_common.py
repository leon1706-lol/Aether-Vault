"""What every AV Driver service needs: the Driver's API and a repository it is pointed at."""
from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
from typing import Any

from av_core.errors import AVError

PIP_COMMAND = 'pip install "aether-vault-lite[driver]"'


def api(context) -> Any:
    """`av_driver.api`. The frame's `driver` hook says how to get it and how to refuse; without one it is imported."""
    hook = context.extra.get("driver")
    if hook:
        return hook()
    try:
        from av_driver import api as driver_api
    except ImportError as missing:
        raise AVError("driver_required", f"AV Driver is not installed: {PIP_COMMAND}") from missing
    return driver_api


@contextmanager
def opened(repo: str):
    """(repository, scope) of a folder or remote:// address, closed afterwards."""
    from ..sdk.driver import driver_repo

    repository, scope = driver_repo.open_spec(repo)
    try:
        yield repository, scope
    finally:
        close = getattr(repository, "close", None)
        if close:
            close()


def with_repository(repo: str, call: Callable) -> Any:
    with opened(repo) as (repository, scope):
        return call(repository, scope)


def version_of(repo: str, ref: str | None) -> str:
    """The version meant when none is named: HEAD of a folder, main of a registry project."""
    return ref or ("main" if repo.startswith("remote://") else "HEAD")
