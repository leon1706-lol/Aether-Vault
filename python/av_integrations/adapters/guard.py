"""What a source reads was written by somebody else. A file or answer of an unexpected shape ends as `Damaged`, with the
cause attached, and never as a traceback."""
from __future__ import annotations

import functools
import inspect
from collections.abc import Callable, Iterator
from typing import Any

from av_plugin_sdk.base import Source
from av_plugin_sdk.errors import Damaged

_SHAPE = (AttributeError, IndexError, KeyError, OverflowError, RecursionError, TypeError, ValueError)
_METHODS = ("inspect", "revisions", "files", "runs")


def _damaged(source: Source, error: Exception) -> Damaged:
    return Damaged(f"{type(source).__name__} read something of an unexpected shape ({type(error).__name__}: "
                   f"{str(error)[:120]})")


def _guarded(method: Callable[..., Any]) -> Callable[..., Any]:
    def walk(source: Source, found: Iterator[Any]) -> Iterator[Any]:
        try:
            yield from found
        except _SHAPE as error:
            raise _damaged(source, error) from error

    @functools.wraps(method)
    def call(source: Source, *args: Any, **kwargs: Any) -> Any:
        try:
            found = method(source, *args, **kwargs)
        except _SHAPE as error:
            raise _damaged(source, error) from error
        return walk(source, found) if inspect.isgenerator(found) else found

    call.guarded = True  # type: ignore[attr-defined]
    return call


def guard(source: type[Source]) -> None:
    """Wrap the reading methods of one source class, once."""
    for name in _METHODS:
        method = getattr(source, name, None)
        if method is not None and not getattr(method, "guarded", False):
            setattr(source, name, _guarded(method))
