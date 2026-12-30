"""`plugin.json`: what a plugin is, what it may touch and how it was tested. The JSON Schema
`plugin-1.0.schema.json` in AV says the same; a test holds the two together."""
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MANIFEST_VERSION = 1
KINDS = ("source", "destination", "storage", "framework", "workflow")
TESTED_WITH = ("live", "local-server", "emulator", "recorded")
PERMISSION_KEYS = ("network", "connections", "read_paths", "write_paths", "subprocess")
ID_PATTERN = re.compile(r"[a-z0-9-]{2,64}\Z")
_VERSION = re.compile(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?")
_CLAUSE = re.compile(r"\s*(>=|<=|==|!=|<|>)\s*(\d+(?:\.\d+){0,2})\s*\Z")


class ManifestError(ValueError):
    pass


def version_tuple(text: str) -> tuple[int, int, int]:
    """The release numbers of a version; suffixes such as `.dev3` are left out."""
    match = _VERSION.match(text.strip())
    if not match:
        raise ManifestError(f"not a version: {text!r}")
    return tuple(int(part or 0) for part in match.groups())  # type: ignore[return-value]


def satisfies(version: str, spec: str) -> bool:
    """`spec` is comma-separated clauses such as `>=1.0,<2`; an empty spec allows every version."""
    have = version_tuple(version)
    for clause in filter(None, (part.strip() for part in spec.split(","))):
        match = _CLAUSE.match(clause)
        if not match:
            raise ManifestError(f"not a version range: {spec!r}")
        operator, want = match.group(1), version_tuple(match.group(2))
        if not {">=": have >= want, "<=": have <= want, "==": have == want, "!=": have != want,
                "<": have < want, ">": have > want}[operator]:
            return False
    return True


@dataclass(frozen=True)
class Manifest:
    id: str
    name: str
    version: str
    sdk: str
    kind: str
    entry: str
    capabilities: tuple[str, ...] = ()
    level: int = 1
    requires: Mapping[str, Any] = field(default_factory=dict)
    permissions: Mapping[str, Any] = field(default_factory=dict)
    source_versions: str = ""
    license: str = ""
    homepage: str = ""
    publisher: str = ""
    tested_with: tuple[str, ...] = ()
    checked_against: tuple[Mapping[str, str], ...] = ()
    manifest_version: int = MANIFEST_VERSION

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> Manifest:
        if not isinstance(data, Mapping):
            raise ManifestError("a manifest is a JSON object")
        if data.get("manifest_version") != MANIFEST_VERSION:
            raise ManifestError(f"unknown manifest_version {data.get('manifest_version')!r}; this SDK reads {MANIFEST_VERSION}")
        missing = [key for key in ("id", "name", "version", "sdk", "kind", "entry", "license", "publisher")
                   if not isinstance(data.get(key), str) or not data[key].strip()]
        if missing:
            raise ManifestError(f"missing or empty: {', '.join(missing)}")
        if not ID_PATTERN.match(data["id"]):
            raise ManifestError("id must be 2 to 64 lowercase letters, digits or hyphens")
        if data["kind"] not in KINDS:
            raise ManifestError(f"kind must be one of {', '.join(KINDS)}")
        version_tuple(data["version"])
        satisfies("1.0", data["sdk"])
        level = data.get("level", 1)
        if level not in (1, 2, 3, 4):
            raise ManifestError("level must be 1, 2, 3 or 4")
        permissions = data.get("permissions", {})
        unknown = sorted(set(permissions) - set(PERMISSION_KEYS))
        if unknown:  # an unknown permission cannot be shown to the user, so it cannot be granted
            raise ManifestError(f"unknown permissions: {', '.join(unknown)}")
        for key in PERMISSION_KEYS:
            value = permissions.get(key)
            if key == "subprocess":
                if value is not None and not isinstance(value, bool):
                    raise ManifestError("permissions.subprocess must be true or false")
            elif value is not None and not (isinstance(value, list) and all(isinstance(item, str) for item in value)):
                raise ManifestError(f"permissions.{key} must be a list of strings")
        tested = tuple(data.get("tested_with", ()))
        if not set(tested) <= set(TESTED_WITH):
            raise ManifestError(f"tested_with must use {', '.join(TESTED_WITH)}")
        known = {name for name in cls.__dataclass_fields__}
        values = {key: value for key, value in data.items() if key in known}  # unknown fields are ignored
        values["capabilities"] = tuple(data.get("capabilities", ()))
        values["tested_with"] = tested
        values["checked_against"] = tuple(data.get("checked_against", ()))
        return cls(**values)

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key in self.__dataclass_fields__:
            value = getattr(self, key)
            if isinstance(value, tuple):
                value = [dict(item) if isinstance(item, Mapping) else item for item in value]
            elif isinstance(value, Mapping):
                value = dict(value)
            out[key] = value
        return out


def load(path: str | Path) -> Manifest:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ManifestError(f"cannot read {path}: {error}") from error
    return Manifest.from_json(data)
