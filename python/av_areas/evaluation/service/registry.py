"""What the evaluation services share: the repository, and the registry that holds the authoritative answer."""
from __future__ import annotations

from pathlib import Path

from av_core.errors import AVError
from av_engine import remote
from av_engine.repo import load_config


def repository(context) -> Path:
    """The repository of the call. A frame that looks for one only when it is needed gives `context.extra["repo"]`."""
    root = context.root or context.extra.get("repo", lambda: None)()
    if root is None:
        raise AVError("not_a_repo", "Not an Aether-Vault repository. Run 'av init' first.")
    return root


def online(context, why: str) -> tuple:
    """(repository, its configuration, the reachable registry)."""
    root = repository(context)
    return root, load_config(root), remote.require_online(root, why)
