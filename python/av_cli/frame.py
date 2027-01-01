"""What the command line gives an operation: who calls, the repository, and the frame's hooks."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from av_core import operations
from av_core.area import Operation
from av_core.errors import AVError
from av_engine import editions

from .core import fail

__all__ = ["run"]


def run(operation: Operation, request: object, root: Path | None = None, *,
        before_refusal: Callable[[AVError], None] | None = None, **hooks: Any) -> Any:
    """Runs `operation` for the person at this terminal. A refusal ends the command with its exit code under the
    command's own name, after `before_refusal` had a chance to print what led to it."""
    context = operations.Context(caller="cli", root=root, edition=editions.current(), extra=hooks)
    try:
        return operations.run(operation, request, context)
    except AVError as refusal:
        if before_refusal:
            before_refusal(refusal)
        fail(None, refusal.code, refusal.message, data=refusal.data or None)
