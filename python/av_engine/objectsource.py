"""What every source of object bytes is to its reader: the storage error, cancelling and the two base types. Part of
the storage contract (`av_sdk.storage`), kept here so the engine can be a source too."""
from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

from av_engine.sdk_errors import SDKError, error_from_code


class StorageError(SDKError):
    """A contract failure. `.code` is one of the published error codes, `.reason` a stable machine-readable cause."""

    reason: str = ""
    retry_after: float = 0.0  # seconds the registry asked to be left alone

    def __init__(self, code: str, message: str, reason: str = "") -> None:
        super().__init__(code, message)
        self.reason = reason or code


def _fail(code: str, message: str, reason: str = "") -> StorageError:
    error = error_from_code(code, message)
    out = StorageError(error.code, message, reason)
    out.exit_code = error.exit_code  # type: ignore[misc]
    return out


class CancelToken:
    """Cooperative cancellation shared by a caller and the code it started."""

    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def check(self) -> None:
        if self._event.is_set():
            raise _fail("validation", "the operation was cancelled", "cancelled")


@dataclass(frozen=True)
class Capabilities:
    """What one object source can do. A caller picks a fallback when a capability is absent."""

    range_reads: bool
    batch_download: bool
    resume: bool
    compressed_objects: bool
    local: bool


class ObjectSource:
    """Access to the bytes of objects by digest. Local and remote sources share this interface."""

    def capabilities(self) -> Capabilities:
        raise _fail("validation", "this object source has no capabilities", "unsupported")

    def has(self, digest: str) -> bool:
        raise _fail("validation", "this object source has no has", "unsupported")

    def read(self, digest: str, start: int = 0, end: int | None = None, cancel: CancelToken | None = None) -> Iterator[bytes]:
        """Raw bytes of the object between `start` and `end` (exclusive; None = to the end), unverified."""
        raise _fail("validation", "this object source has no read", "unsupported")

    def fetch(self, digest: str, dest: Path, *, cancel: CancelToken | None = None,
              progress: Callable[[int], None] | None = None) -> Path:
        """Writes the whole object to `dest`, verified. Nothing wrong is ever published at `dest`."""
        raise _fail("validation", "this object source has no fetch", "unsupported")


# The public name of these classes stays `av_sdk.storage`, as in 1.16.
for _public in (StorageError, CancelToken, Capabilities, ObjectSource):
    _public.__module__ = "av_sdk.storage"
del _public
