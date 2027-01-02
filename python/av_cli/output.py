"""How a command answers: one JSON envelope under `--output json`, text for a person otherwise."""
from __future__ import annotations

from typing import Any

import click

from av_core import outputmode
from av_core.sizes import size_text

from .core import emit_json

__all__ = ["finish", "machine_readable", "size_text"]


def machine_readable() -> bool:
    """Whether the answer is read by a program (`--output json`), so nothing else may be printed."""
    return outputmode.current_output_mode() == "json"


def finish(command: str, data: Any = None, text: str | None = None, **style: Any) -> bool:
    """Under `--output json` prints the envelope and returns True. Else prints `text`, styled by `style`, and returns
    False, so a command with more to say writes `if finish(name, data): return`."""
    if outputmode.current_output_mode() == "json":
        emit_json(None, command, data=data)
        return True
    if text is not None:
        click.secho(text, **style)
    return False
