"""A source held in memory, for steering the engine: `history` is a list of revisions with their files."""
from __future__ import annotations

import hashlib
import io

from av_plugin_sdk.base import Source
from av_plugin_sdk.types import FileItem, Identity, Inspection, Revision


def revision(name, files, parents=(), refs=(), **more):
    return {"id": name, "files": files, "parents": list(parents), "refs": list(refs), **more}


class Fake(Source):
    history: list = []
    broken: dict = {}  # path -> exception raised by `open`
    hashed = True  # whether the source states a hash
    opened = 0
    records: list = []  # tracker runs

    def detect(self, location):
        return None

    def inspect(self, location, scope):
        return Inspection("fake", location, "1")

    def revisions(self, scope, after=None):
        for r in type(self).history:
            yield Revision(r["id"], tuple(r["parents"]), r.get("author", Identity("Bo", "bo@example.invalid")),
                           r.get("committer"), r.get("time", "2026-01-02T03:04:05+00:00"), "say " + r["id"],
                           tuple(r["refs"]), r.get("extra", {}))

    def runs(self, scope, after=None):
        yield from type(self).records

    def files(self, revision):
        found = next(r for r in type(self).history if r["id"] == revision)["files"]
        for path, content in found.items():
            stated = {"sha256": hashlib.sha256(content).hexdigest()} if type(self).hashed else {}
            yield FileItem(path, len(content), stated, key=f"{revision}\0{path}",
                           reference="elsewhere://x" if path.endswith(".remote") else "")

    def open(self, item, offset=0):
        type(self).opened += 1
        name, _, path = item.key.partition("\0")
        if name.startswith("file:"):
            return io.BytesIO(name[5:].encode()[offset:])
        if path in type(self).broken:
            raise type(self).broken[path]
        content = next(r for r in type(self).history if r["id"] == name)["files"][path]
        if callable(getattr(type(self), "changing", None)):
            content = type(self).changing(path, content)
        return io.BytesIO(content[offset:])
