"""Commands kept under an old spelling until they are removed (development/deprecations.yml)."""
from __future__ import annotations

import copy
import functools

import click


def deprecated_alias(command: click.Command, replacement: str) -> click.Command:
    """A copy of `command` that says where it moved; in JSON mode the envelope stays alone."""
    alias = copy.copy(command)
    inner = command.callback

    @functools.wraps(inner)
    def wrapper(*args, **kwargs):
        from .core import current_output_mode

        if current_output_mode() != "json":
            click.echo(f"Deprecated: `av {command.name}` moves to `{replacement}` and is removed in v2.0.0.", err=True)
        return inner(*args, **kwargs)

    alias.callback = wrapper
    return alias
