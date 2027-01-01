"""How a command answers: one JSON envelope under `--output json`, text for a person otherwise."""
from __future__ import annotations

from typing import Any

import click

from av_core import outputmode

from .core import emit_json

__all__ = ["finish", "size_text"]


def finish(command: str, data: Any = None, text: str | None = None, **style: Any) -> bool:
    """Under `--output json` prints the envelope and returns True. Else prints `text`, styled by `style`, and returns
    False, so a command with more to say writes `if finish(name, data): return`."""
    if outputmode.current_output_mode() == "json":
        emit_json(None, command, data=data)
        return True
    if text is not None:
        click.secho(text, **style)
    return False


def size_text(count: float) -> str:
    """A byte count in the largest unit that keeps it readable (1 KB = 1024 bytes)."""
    if count < 1024:
        return f"{count:.0f} B"
    for unit in ("KB", "MB", "GB"):
        count /= 1024
        if count < 1024:
            return f"{count:.1f} {unit}"
    return f"{count / 1024:.1f} TB"
