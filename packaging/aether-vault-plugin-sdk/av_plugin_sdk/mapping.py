"""How a source's fields become AV's, and the helpers adapters share for it."""
from __future__ import annotations

import datetime as _dt
import re
from collections.abc import Iterable
from dataclasses import dataclass

from .types import Record

# What happens to a source field. The report prints it and the source guide renders it.
KINDS = ("mapped", "source-metadata", "not-mapped", "lossy")


@dataclass(frozen=True)
class Field(Record):
    source: str
    target: str = ""
    kind: str = "mapped"
    note: str = ""

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"kind must be one of {', '.join(KINDS)}")
        if self.kind in ("mapped", "lossy") and not self.target:
            raise ValueError(f"{self.source}: a mapped field names its target")


def check_table(table: Iterable[Field]) -> None:
    seen: set[str] = set()
    for row in table:
        if row.source in seen:
            raise ValueError(f"{row.source} is mapped twice")
        seen.add(row.source)


def timestamp(value: int | float | str, *, unit: str = "s") -> str:
    """ISO 8601. A number is a time since 1970 in UTC (`unit` s or ms); a string keeps its own zone and precision."""
    if isinstance(value, str):
        _dt.datetime.fromisoformat(value.replace("Z", "+00:00"))  # raises on anything else
        return value
    seconds = value / 1000 if unit == "ms" else value
    return _dt.datetime.fromtimestamp(seconds, tz=_dt.timezone.utc).isoformat().replace("+00:00", "Z")


_METRIC_BAD = re.compile(r"[^A-Za-z0-9_./:-]+")


def metric_name(name: str) -> str:
    """A name AV accepts; the caller records the original when this changes it."""
    return _METRIC_BAD.sub("_", name.strip()).strip("_") or "metric"


_LICENCES = {"apache license 2.0": "Apache-2.0", "apache 2.0": "Apache-2.0", "apache-2.0": "Apache-2.0", "mit": "MIT",
             "mit license": "MIT", "bsd-3-clause": "BSD-3-Clause", "cc-by-4.0": "CC-BY-4.0", "cc0-1.0": "CC0-1.0",
             "gpl-3.0": "GPL-3.0-only", "openrail": "OpenRAIL"}


def licence_name(text: str) -> str:
    """The SPDX name where it is certain, else the text unchanged."""
    return _LICENCES.get(text.strip().lower(), text.strip())


_FORMATS = {".safetensors": "safetensors", ".gguf": "gguf", ".onnx": "onnx", ".pt": "pytorch", ".pth": "pytorch",
            ".ckpt": "checkpoint", ".h5": "hdf5", ".keras": "keras", ".pb": "tensorflow", ".npz": "numpy"}


def model_format(path: str) -> str:
    """"" when the name says nothing; AV's own inspection reads the content."""
    lowered = path.lower()
    return next((name for ending, name in _FORMATS.items() if lowered.endswith(ending)), "")
