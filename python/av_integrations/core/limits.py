"""Limits for data from a source that is not trusted. Nothing from a source is executed or unpickled."""
from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from av_plugin_sdk.errors import Damaged
from av_server.relpath import rel_path_problem

from ..rules.paths import case_twins


@dataclass(frozen=True)
class Limits:
    depth: int = 64  # folders in one path
    files: int = 5_000_000
    total_bytes: int = 100 * 10**12
    ratio: int = 200  # unpacked size over packed size, above 1 MiB
    metadata_bytes: int = 64 * 1024  # per commit
    json_bytes: int = 256 * 1024 * 1024
    json_depth: int = 64


DEFAULT = Limits()


@dataclass(frozen=True)
class Problem:
    path: str
    reason: str
    refused: bool  # False: it can be imported, but not on every system


def check_paths(paths: Iterable[str], limits: Limits = DEFAULT) -> list[Problem]:
    """Unsafe paths are refused. Names Windows cannot hold and names that differ only in case are reported, not refused:
    the project may live on Linux only."""
    found: list[Problem] = []
    safe: list[str] = []
    for count, path in enumerate(paths, 1):
        if count > limits.files:
            raise Damaged(f"the source holds more than {limits.files} files", next_step="Narrow it with --select.")
        reason = rel_path_problem(path, windows=False)
        if reason:
            found.append(Problem(path, reason, True))
            continue
        if path.count("/") >= limits.depth:
            found.append(Problem(path, f"deeper than {limits.depth} folders", True))
            continue
        windows = rel_path_problem(path, windows=True)
        if windows:
            found.append(Problem(path, f"not possible on Windows: {windows}", False))
        safe.append(path)
    found += [Problem(path, f"differs from '{other}' only in upper and lower case", False) for path, other in case_twins(safe)]
    return found


class Budget:
    """Running totals of one source."""

    def __init__(self, limits: Limits = DEFAULT) -> None:
        self.limits, self.bytes = limits, 0

    def add(self, size: int) -> None:
        if size < 0:
            raise Damaged("the source states a negative file size")
        self.bytes += size
        if self.bytes > self.limits.total_bytes:
            raise Damaged(f"the source holds more than {self.limits.total_bytes} bytes", next_step="Narrow it with --select.")

    def unpacked(self, packed: int, unpacked: int) -> None:
        if unpacked > 1024 * 1024 and unpacked > max(packed, 1) * self.limits.ratio:
            raise Damaged(f"packed data grows more than {self.limits.ratio} times when unpacked; refused as a bomb")


def _depth(text: str, limit: int) -> None:
    """Counted before parsing, so that deep nesting cannot exhaust the stack."""
    depth, quoted, escaped = 0, False, False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in "[{":
            depth += 1
            if depth > limit:
                raise Damaged(f"JSON nested deeper than {limit}")
        elif char in "]}":
            depth -= 1


def load_json(data: bytes | str, limits: Limits = DEFAULT) -> Any:
    if len(data) > limits.json_bytes:
        raise Damaged(f"a JSON document larger than {limits.json_bytes} bytes")
    try:
        text = data.decode("utf-8-sig") if isinstance(data, bytes) else data
        _depth(text, limits.json_depth)
        return json.loads(text)
    except (UnicodeDecodeError, ValueError) as error:
        raise Damaged(f"not valid JSON: {error}") from error


def fit_metadata(extra: dict[str, Any], limits: Limits = DEFAULT) -> tuple[dict[str, Any], dict[str, Any]]:
    """(what fits into a commit, what does not). The caller keeps the rest as a file: nothing is dropped."""
    kept: dict[str, Any] = {}
    rest: dict[str, Any] = {}
    size = 2
    for key in sorted(extra):
        piece = len(json.dumps({key: extra[key]}, default=str).encode("utf-8"))
        if size + piece <= limits.metadata_bytes:
            kept[key] = extra[key]
            size += piece
        else:
            rest[key] = extra[key]
    return kept, rest
