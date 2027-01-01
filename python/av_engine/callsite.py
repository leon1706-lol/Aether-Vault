"""What a service needs from whoever called it: the repository of the call and its reachable registry."""
from __future__ import annotations

from pathlib import Path

from av_core.errors import AVError
from av_core.operations import Context

from . import remote
from .repo import load_config


def repository(context: Context) -> Path:
    """The repository of the call. A frame that looks for one only when it is needed gives `context.extra["repo"]`."""
    root = context.root or context.extra.get("repo", lambda: None)()
    if root is None:
        raise AVError("not_a_repo", "Not an Aether-Vault repository. Run 'av init' first.")
    return root


def online(context: Context, why: str) -> tuple:
    """(repository, its configuration, the reachable registry)."""
    root = repository(context)
    return root, load_config(root), remote.require_online(root, why)
