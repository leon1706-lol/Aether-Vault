"""The two interfaces of the adapter contract, version 1."""
from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import BinaryIO, ClassVar

from .context import Connection, Context
from .mapping import Field
from .types import Detection, FileItem, Inspection, Report, Revision, RunRecord, Scope, Warn

CONTRACT_VERSION = 1


class _Adapter:
    #: each source field and what becomes of it
    MAPPING: ClassVar[tuple[Field, ...]] = ()

    def __init__(self, context: Context | None = None) -> None:
        self.context = context or Context()

    def connect(self, connection: Connection | None) -> None:
        self.context.connection = connection
        if connection:
            self.context.hide(connection.secret)

    def close(self) -> None:
        pass


class Source(_Adapter):
    """Reads an external system. No method may change it."""

    def detect(self, location: str) -> Detection | None:
        """Quick, offline where possible: is this location mine?"""
        raise NotImplementedError

    def inspect(self, location: str, scope: Scope) -> Inspection:
        """Also remembers the location; the calls below refer to it."""
        raise NotImplementedError

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        """Parents before children, the same order every time; `after` continues behind that revision."""
        raise NotImplementedError

    def files(self, revision: str) -> Iterator[FileItem]:
        raise NotImplementedError

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        raise NotImplementedError

    def runs(self, scope: Scope, after: str | None = None) -> Iterator[RunRecord]:
        return iter(())


class Destination(_Adapter):
    """Writes into an external system. It never replaces what is there without being told to."""

    def check(self, location: str, scope: Scope) -> list[Warn]:
        """What cannot be carried over, said before anything is written."""
        raise NotImplementedError

    def put(self, item: FileItem, data: BinaryIO) -> str:
        """Stores one file and returns its address there."""
        raise NotImplementedError

    def finish(self, records: Iterable[Revision], report: Report) -> None:
        raise NotImplementedError
