"""The data an adapter hands to AV. All frozen, all JSON round trip (`to_json`/`from_json`), so the same values cross
the process boundary of a plugin written in another language."""
from __future__ import annotations

import dataclasses
import typing
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

# The state every migrated item ends in; the report counts each.
STATES = ("preserved", "converted", "partial", "referenced", "unsupported", "failed")


class Record:
    """JSON round trip for the dataclasses below. Unknown fields of a newer writer are ignored."""

    def to_json(self) -> dict[str, Any]:
        return {f.name: _plain(getattr(self, f.name)) for f in dataclasses.fields(self)}  # type: ignore[arg-type]

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> Any:
        hints = typing.get_type_hints(cls)
        values = {f.name: _build(hints[f.name], data[f.name])
                  for f in dataclasses.fields(cls) if f.name in data}  # type: ignore[arg-type]
        return cls(**values)


def _plain(value: Any) -> Any:
    if isinstance(value, Record):
        return value.to_json()
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    return value


def _build(hint: Any, value: Any) -> Any:
    origin, args = typing.get_origin(hint), typing.get_args(hint)
    if origin is tuple:
        return tuple(_build(args[0], item) for item in value)
    if value is not None and isinstance(hint, type) and issubclass(hint, Record):
        return hint.from_json(value)
    if type(None) in args and value is not None:
        return _build(next(a for a in args if a is not type(None)), value)
    return value


@dataclass(frozen=True)
class Identity(Record):
    name: str
    email: str = ""


@dataclass(frozen=True)
class Scope(Record):
    """What to take: patterns over names, the mode, and a lower time limit."""

    select: tuple[str, ...] = ()
    history: bool = True
    since: str = ""


@dataclass(frozen=True)
class Detection(Record):
    platform: str
    location: str
    version: str = ""
    confidence: str = "exact"  # exact, likely or uncertain
    needs_auth: bool = False
    details: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Warn(Record):
    code: str
    message: str
    item: str = ""


@dataclass(frozen=True)
class Inspection(Record):
    platform: str
    location: str
    version: str = ""
    refs: tuple[str, ...] = ()
    revisions: int = 0
    files: int = 0
    bytes: int = 0
    runs: int = 0
    warnings: tuple[Warn, ...] = ()
    details: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Revision(Record):
    id: str
    parents: tuple[str, ...] = ()
    author: Identity | None = None
    committer: Identity | None = None
    time: str = ""  # as the source wrote it, with its time zone
    message: str = ""
    refs: tuple[str, ...] = ()  # names such as heads/main and tags/v1
    extra: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class FileItem(Record):
    path: str
    size: int
    hashes: Mapping[str, str] = field(default_factory=dict)  # algorithm -> hex, as the source states them
    key: str = ""  # what `open` needs; the path when empty
    mode: str = ""  # "" for a file, "exec" for an executable one
    reference: str = ""  # an address, when the bytes are left at the source


@dataclass(frozen=True)
class MetricPoint(Record):
    step: int
    value: float
    time: str = ""


@dataclass(frozen=True)
class MetricSeries(Record):
    name: str
    points: tuple[MetricPoint, ...] = ()


@dataclass(frozen=True)
class RunRecord(Record):
    id: str
    name: str = ""
    experiment: str = ""
    status: str = ""
    started: str = ""
    ended: str = ""
    params: Mapping[str, Any] = field(default_factory=dict)
    tags: Mapping[str, str] = field(default_factory=dict)
    metrics: tuple[MetricSeries, ...] = ()
    artifacts: tuple[FileItem, ...] = ()
    parent: str = ""
    commit: str = ""  # the source commit the run names, never guessed
    extra: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Outcome(Record):
    """One item's end, with the three separate answers: moved, checked, meaning converted."""

    item: str
    state: str
    transferred: bool = False
    verified: bool = False
    converted: bool = False
    reason: str = ""

    def __post_init__(self) -> None:
        if self.state not in STATES:
            raise ValueError(f"state must be one of {', '.join(STATES)}")


@dataclass(frozen=True)
class Report(Record):
    platform: str
    outcomes: tuple[Outcome, ...] = ()
    warnings: tuple[Warn, ...] = ()

    def counts(self) -> dict[str, int]:
        return {state: sum(o.state == state for o in self.outcomes) for state in STATES}
