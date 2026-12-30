"""The migration manifest: hashed rows for files, revisions, metadata, references and links, and one root over each
kind and over all. Each row has two hashes: a plain one, the same for the same source, and a salted one for sharing."""
from __future__ import annotations

import hashlib
import json
import secrets
from collections.abc import Iterable, Mapping
from typing import Any

from av_integrations.rules.manifest import root

SECTIONS = ("files", "revisions", "metadata", "references", "links")


def _sha(*parts: bytes) -> str:
    return hashlib.sha256(b"".join(parts)).hexdigest()


def _join(left: str, right: str) -> str:
    return _sha(b"node\0", left.encode(), right.encode())


def leaf(section: str, row: Mapping[str, Any], salt: str = "") -> str:
    canonical = json.dumps(dict(row), sort_keys=True, separators=(",", ":"))
    return _sha(b"leaf\0", section.encode(), b"\0", salt.encode(), b"\0", canonical.encode())


class Manifest:
    def __init__(self) -> None:
        self.rows: dict[str, list[tuple[dict[str, Any], str]]] = {section: [] for section in SECTIONS}

    def add(self, section: str, row: Mapping[str, Any], salt: str | None = None) -> None:
        self.rows[section].append((dict(row), secrets.token_hex(16) if salt is None else salt))

    def extend(self, section: str, rows: Iterable[Mapping[str, Any]]) -> None:
        for row in rows:
            self.add(section, row)

    def counts(self) -> dict[str, int]:
        return {section: len(rows) for section, rows in self.rows.items()}

    def roots(self, *, salted: bool) -> dict[str, str]:
        """One root per section."""
        return {section: root([leaf(section, row, salt if salted else "") for row, salt in rows], _join, _sha(b""))
                for section, rows in self.rows.items()}

    def plain_root(self) -> str:
        """One hash over everything: equal for equal content, whatever the order of the rows."""
        return _sha(b"all\0", "".join(self.roots(salted=False)[section] for section in SECTIONS).encode())

    def record(self) -> dict[str, Any]:
        """The private record: rows with their salts."""
        return {"manifest_version": 1, "plain_root": self.plain_root(),
                "rows": {section: [{"row": row, "salt": salt} for row, salt in rows]
                         for section, rows in self.rows.items()}}

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> Manifest:
        made = cls()
        for section, entries in record["rows"].items():
            for entry in entries:
                made.add(section, entry["row"], entry["salt"])
        return made
