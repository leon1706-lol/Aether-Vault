"""What every adapter is given: its settings, the approved connection, logging without secrets, progress, cancel,
retries, a temporary folder and resume marks. AV fills it with its own transport and limits; tests use the defaults."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar

from .errors import Cancelled, PluginError, RateLimited

T = TypeVar("T")
LOG_FIELDS = ("migration", "adapter", "item", "step", "attempt", "bytes", "ms")


@dataclass(frozen=True)
class Connection:
    """An approved connection. The secret is never part of `repr`, logs or JSON."""

    name: str
    kind: str
    url: str = ""
    secret: str = field(default="", repr=False)
    options: Mapping[str, str] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {"name": self.name, "kind": self.kind, "url": self.url, "options": dict(self.options)}


class ResumeMarks:
    """Where each step stopped, in one small file."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self._marks: dict[str, str] = {}
        if path and path.is_file():
            self._marks = json.loads(path.read_text(encoding="utf-8"))

    def get(self, key: str) -> str | None:
        return self._marks.get(key)

    def set(self, key: str, value: str) -> None:
        self._marks[key] = value
        if self.path:
            temporary = self.path.with_suffix(".tmp")
            temporary.write_bytes(json.dumps(self._marks).encode("utf-8"))
            os.replace(temporary, self.path)


class Context:
    def __init__(self, *, adapter: str = "", migration: str = "", settings: Mapping[str, Any] | None = None,
                 connection: Connection | None = None, http: Any = None, sink: Callable[[dict[str, Any]], None] | None = None,
                 progress: Callable[[int, int, str], None] | None = None, temporary: Path | None = None,
                 marks: Path | None = None, sleep: Callable[[float], None] = time.sleep) -> None:
        self.adapter, self.migration = adapter, migration
        self.settings = dict(settings or {})
        self.connection = connection
        self.http = http
        self._sink = sink or (lambda record: None)
        self._progress = progress or (lambda done, total, item: None)
        self._temporary = temporary
        self.marks = ResumeMarks(marks)
        self._sleep = sleep
        self._cancel = threading.Event()
        self._secrets = [connection.secret] if connection and connection.secret else []

    def setting(self, name: str, default: T) -> T:
        """A setting of the type of its default."""
        value: T = self.settings.get(name, default)
        if default is not None and not isinstance(value, type(default)):
            raise PluginError(f"setting {name} must be of type {type(default).__name__}")
        return value

    def hide(self, secret: str) -> None:
        """Another value that must never appear in a log, such as a short-lived token."""
        if secret:
            self._secrets.append(secret)

    def redact(self, text: str) -> str:
        for secret in self._secrets:
            text = text.replace(secret, "***")
        return text

    def log(self, message: str, **fields: Any) -> None:
        unknown = sorted(set(fields) - set(LOG_FIELDS))
        if unknown:
            raise ValueError(f"unknown log fields: {', '.join(unknown)}")
        record: dict[str, Any] = {"migration": self.migration, "adapter": self.adapter}
        record.update(fields)
        record["message"] = self.redact(message)
        self._sink({key: self.redact(value) if isinstance(value, str) else value for key, value in record.items()})

    def progress(self, done: int, total: int, item: str = "") -> None:
        self._progress(done, total, item)

    def cancel(self) -> None:
        self._cancel.set()

    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def check_cancelled(self) -> None:
        if self.cancelled():
            raise Cancelled("cancelled")

    def retry(self, call: Callable[[], T], *, attempts: int = 5, first_wait: float = 1.0) -> T:
        """Repeats on a lost connection or a rate limit, waiting longer each time."""
        for attempt in range(1, attempts + 1):
            self.check_cancelled()
            try:
                return call()
            except (RateLimited, ConnectionError, TimeoutError) as error:
                if attempt == attempts:
                    raise
                wait = getattr(error, "retry_after", None) or first_wait * 2 ** (attempt - 1)
                self.log(f"retrying after {wait:g} s: {error}", step="retry", attempt=attempt)
                self._sleep(wait)
        raise ValueError("attempts must be at least 1")

    def temporary_folder(self) -> Path:
        if self._temporary is None:
            self._temporary = Path(tempfile.mkdtemp(prefix="av-plugin-"))
        self._temporary.mkdir(parents=True, exist_ok=True)
        return self._temporary
