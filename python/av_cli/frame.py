"""What the command line gives an operation: who calls, the repository, and the frame's hooks."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from av_core import operations
from av_core.area import Operation
from av_core.errors import AVError
from av_engine import editions
from av_engine.freeze import refuse_if_frozen

from .core import fail

__all__ = ["freeze_guard", "run"]


def run(operation: Operation, request: object, root: Path | None = None, *,
        before_refusal: Callable[[AVError], object] | None = None, command: str | None = None, **hooks: Any) -> Any:
    """Runs `operation` for the person at this terminal. A refusal ends the command with its exit code under the
    command's own name, or `command`, after `before_refusal` had a chance to print what led to it; when that returns true, the
    one-line error text is left out."""
    context = operations.Context(caller="cli", root=root, edition=editions.current(), extra=hooks)
    try:
        return operations.run(operation, request, context)
    except AVError as refusal:
        said = bool(before_refusal(refusal)) if before_refusal else False
        fail(None, refusal.code, refusal.message, command=command, data=refusal.data or None, quiet_text=said)


def freeze_guard(repo_root: Path) -> None:
    """At the top of every promotion and self-edit command outside an operation: exit 18 while the project is frozen."""
    try:
        refuse_if_frozen(repo_root)
    except AVError as refusal:
        fail(None, refusal.code, refusal.message)
