"""The conformance tests. A plugin author subclasses `SourceConformance`, says how to build the adapter and where a
small sample source is, and runs it with pytest. Every adapter built into AV passes the same class.

    class TestMine(SourceConformance):
        def make_source(self, context):
            return MySource(context)

        def location(self):
            return str(SAMPLE)
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from .base import Source
from .context import LOG_FIELDS, Context
from .mapping import check_table
from .types import Detection, FileItem, Revision, Scope


def snapshot(location: str) -> dict[str, str]:
    """Every file under a local source with its hash; empty for an address."""
    root = Path(location)
    if root.is_file():
        return {root.name: hashlib.sha256(root.read_bytes()).hexdigest()}
    if not root.is_dir():
        return {}
    return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob("*")) if path.is_file()}


def safe_path(path: str) -> bool:
    """A relative path with forward slashes and no part that leads out of the tree."""
    if not path or "\0" in path or "\\" in path or path.startswith("/") or (len(path) > 1 and path[1] == ":"):
        return False
    return all(part not in ("", ".", "..") for part in path.split("/"))


class SourceConformance:
    records: list[dict[str, Any]]

    def make_source(self, context: Context) -> Source:
        raise NotImplementedError

    def location(self) -> str:
        raise NotImplementedError

    def scope(self) -> Scope:
        return Scope()

    def source(self) -> Source:
        self.records = []
        source = self.make_source(Context(adapter="conformance", sink=self.records.append))
        source.inspect(self.location(), self.scope())
        return source

    def _revisions(self, source: Source, after: str | None = None) -> list[Revision]:
        return list(source.revisions(self.scope(), after))

    def _files(self, source: Source) -> list[tuple[str, FileItem]]:
        return [(r.id, item) for r in self._revisions(source) for item in source.files(r.id)]

    def test_detect_finds_the_sample_and_changes_nothing(self) -> None:
        before = snapshot(self.location())
        found = self.make_source(Context()).detect(self.location())
        assert isinstance(found, Detection) and found.location
        assert snapshot(self.location()) == before

    def test_reading_everything_changes_nothing(self) -> None:
        before = snapshot(self.location())
        source = self.source()
        for _, item in self._files(source):
            with source.open(item) as data:
                data.read()
        list(source.runs(self.scope()))
        source.close()
        assert snapshot(self.location()) == before

    def test_parents_come_before_children(self) -> None:
        seen: set[str] = set()
        every = self._revisions(self.source())
        known = {r.id for r in every}
        for revision in every:
            assert revision.id not in seen, f"{revision.id} is listed twice"
            missing = [p for p in revision.parents if p in known and p not in seen]
            assert not missing, f"{revision.id} comes before its parents {missing}"
            seen.add(revision.id)

    def test_the_order_is_stable_and_resume_continues(self) -> None:
        first = [r.id for r in self._revisions(self.source())]
        source = self.source()
        assert [r.id for r in self._revisions(source)] == first
        for position, revision in enumerate(first):
            assert [r.id for r in self._revisions(source, after=revision)] == first[position + 1:]

    def test_files_have_safe_paths_and_true_sizes_and_hashes(self) -> None:
        source = self.source()
        for _, item in self._files(source):
            assert safe_path(item.path), f"unsafe path {item.path!r}"
            if item.reference:
                continue
            with source.open(item) as data:
                content = data.read()
            assert len(content) == item.size, item.path
            for algorithm, value in item.hashes.items():
                if algorithm in ("md5", "sha1", "sha256"):
                    assert hashlib.new(algorithm, content).hexdigest() == value.lower(), item.path

    def test_reading_from_an_offset_gives_the_rest(self) -> None:
        source = self.source()
        for _, item in self._files(source):
            if item.reference or item.size < 2:
                continue
            with source.open(item) as whole, source.open(item, item.size // 2) as rest:
                assert rest.read() == whole.read()[item.size // 2:], item.path

    def test_records_survive_json(self) -> None:
        source = self.source()
        for revision in self._revisions(source):
            assert Revision.from_json(revision.to_json()) == revision
        for _, item in self._files(source):
            assert FileItem.from_json(item.to_json()) == item

    def test_the_mapping_table_is_sound_and_logs_use_the_shared_fields(self) -> None:
        source = self.source()
        check_table(source.MAPPING)
        assert source.MAPPING, "every source field has a fate"
        self._files(source)
        for record in self.records:
            assert set(record) <= set(LOG_FIELDS) | {"message"}
