"""`av_engine.remote` for commands: a refusal ends the command with its exit code, under the command's own name."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from av_core.errors import AVError
from av_engine import remote

from .core import fail

__all__ = ["registry", "require", "send", "call", "look"]

send = remote.send


def registry(repo_root: Path) -> Any:
    return remote.registry(repo_root)


def require(repo_root: Path, why: str) -> Any:
    try:
        return remote.require_online(repo_root, why)
    except AVError as exc:
        fail(None, exc.code, exc.message)


def call(client: Any, method: str, path: str, *, command: str | None = None, **kwargs: Any) -> Any:
    try:
        return remote.call(client, method, path, **kwargs)
    except AVError as exc:
        fail(None, exc.code, exc.message, command=command)


def look(client: Any, path: str, *, command: str | None = None, **kwargs: Any) -> Any:
    try:
        return remote.look(client, path, **kwargs)
    except AVError as exc:
        fail(None, exc.code, exc.message, command=command)
