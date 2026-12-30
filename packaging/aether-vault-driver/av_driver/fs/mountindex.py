"""The mount index of one commit (`AVIX` 1): what a mount shows, written once and then mapped instead of rebuilt.

Little endian, sections 8-byte aligned: header, node table (40 bytes per node, row `i` is inode `i + 1`, the children of a
folder next to each other and sorted by the bytes of their names), names, file entries, and a small JSON block. The header
carries the SHA-256 of everything after it. Every offset is checked against its section before it is used."""
from __future__ import annotations

import contextlib
import hashlib
import json
import mmap
import struct
from collections.abc import Callable, ItemsView, Iterator, Mapping, ValuesView
from pathlib import Path
from typing import Any

from av_driver.core import nativecore
from av_driver.fs.tree import DIR, FILE, ROOT, Node, Tree
from av_driver.rules import mountindex as rule
from av_driver.rules import names
from av_sdk.storage import FileEntry, Piece, Snapshot

MAGIC, VERSION = b"AVIX", 1
# magic, version, commit, nodes, files, total size, timestamp, names at/len, entries at/len, meta at/len, payload digest
_MOST = (1 << 64) - 1
HEADER = struct.Struct("<4sI32sQQQdQQQQQQ32s")
NODE = struct.Struct("<IIHBBIIIQQ")  # parent, name at, name length, kind, -, children, first child, -, size, entry at
_KINDS = (DIR, FILE)
_PIECE = struct.Struct("<32sQQ")
SEARCHES = 32  # names searched in one folder before all its names are read


class Damaged(ValueError):
    """The index does not hold what it says: it is thrown away and built again from the commit."""


def _padded(data: bytes) -> bytes:
    return data + bytes(-len(data) % 8)


def _text(value: str, width: str = "<H") -> bytes:
    raw = value.encode("utf-8")
    return struct.pack(width, len(raw)) + raw


def _digest(value: str) -> bytes:
    try:
        raw = bytes.fromhex(value)
    except ValueError:
        raw = b""
    if len(raw) != 32 or raw.hex() != value:
        raise ValueError(f"not a digest the index can hold: {value!r}")
    return raw


def _optional(value: str | None) -> bytes:
    return b"\x00" if value is None else b"\x01" + _digest(value)


def _entry(found: FileEntry) -> bytes:
    parts = [_digest(found.hash), _optional(found.blocks), _text(found.type), _text(found.kind), struct.pack("<I", len(found.pieces))]
    for piece in found.pieces:
        parts.append(_PIECE.pack(_digest(piece.digest), piece.offset, piece.size) + _text(piece.name) + _optional(piece.blocks))
    return b"".join(parts)


def build(snapshot: Snapshot, tree: Tree, clean: tuple[str, ...] = ()) -> bytes:
    """The index of `snapshot`, whose tree is `tree`. `clean` names the systems that can show every name as it is.
    ValueError when something in it has no place in the format."""
    meta = json.dumps({"parents": list(snapshot.parents), "verified": snapshot.verified, "clean": list(clean),
                       "collisions": bool(tree.case_collisions())}, separators=(",", ":"))
    native = nativecore.core()
    if native is not None:  # the same bytes, without building them object by object
        made = bytearray(native.index_build(snapshot.commit, snapshot.timestamp, sorted(snapshot.files.items()), meta))
        made[HEADER.size - 32:HEADER.size] = hashlib.sha256(memoryview(made)[HEADER.size:]).digest()
        return bytes(made)
    order: list[Node] = [node for node in (tree.node(ino) for ino in range(1, len(tree) + 1)) if node is not None]
    if len(order) != len(tree):
        raise ValueError("the tree's inodes are not contiguous")
    name_block, entry_block, rows = bytearray(), bytearray(), bytearray()
    files = total = 0
    for node in order:
        raw = node.name.encode("utf-8")
        children = node.children
        if children and children != tuple(range(children[0], children[0] + len(children))):
            raise ValueError("the children of a folder are not next to each other")
        entry_at = 0
        if node.entry is not None:
            entry_at = len(entry_block)
            entry_block += _entry(node.entry)
            files += 1
            total = min(total + node.size, _MOST)  # sizes that add past 64 bits are a made-up commit: the total stops there
        rows += NODE.pack(node.parent, len(name_block), len(raw), _KINDS.index(node.kind), 0, len(children),
                          children[0] if children else 0, 0, node.size, entry_at)
        name_block += raw
    names_at = HEADER.size + len(rows)
    entries_at = names_at + len(_padded(bytes(name_block)))
    meta_at = entries_at + len(_padded(bytes(entry_block)))
    described = meta.encode("utf-8")
    payload = bytes(rows) + _padded(bytes(name_block)) + _padded(bytes(entry_block)) + described
    header = HEADER.pack(MAGIC, VERSION, _digest(snapshot.commit), len(order), files, total, snapshot.timestamp, names_at,
                         len(name_block), entries_at, len(entry_block), meta_at, len(described), hashlib.sha256(payload).digest())
    return header + payload


@contextlib.contextmanager
def _checked() -> Iterator[None]:
    """The compiled reader reports damage as a ValueError; the caller knows it as `Damaged`."""
    try:
        yield
    except ValueError as exc:
        raise Damaged(str(exc)) from exc


class _Reader:
    def __init__(self, data: Any, commit: str, check_payload: bool) -> None:
        if len(data) < HEADER.size:
            raise Damaged("shorter than a header")
        (magic, version, raw_commit, self.count, self.files, self.total, self.timestamp, self.names_at, self.names_len,
         self.entries_at, self.entries_len, meta_at, meta_len, digest) = HEADER.unpack_from(data, 0)
        if magic != MAGIC or version != VERSION:
            raise Damaged("not an index of this version")
        if raw_commit.hex() != commit:
            raise Damaged("the index of another commit")
        ordered = (HEADER.size + self.count * NODE.size <= self.names_at
                   and self.names_at + self.names_len <= self.entries_at
                   and self.entries_at + self.entries_len <= meta_at
                   and meta_at + meta_len == len(data))
        if not self.count or not ordered or self.files >= self.count:  # the root is never a file
            raise Damaged("a section lies outside the file")
        if check_payload and hashlib.sha256(memoryview(data)[HEADER.size:]).digest() != digest:
            raise Damaged("the content does not match its digest")
        try:
            meta = json.loads(bytes(data[meta_at:meta_at + meta_len]).decode("utf-8"))
            self.parents = tuple(str(p) for p in meta["parents"])
            self.verified, self.collisions = bool(meta["verified"]), bool(meta["collisions"])
            self.clean = tuple(str(system) for system in meta["clean"])
        except (ValueError, KeyError, TypeError) as exc:
            raise Damaged("the description cannot be read") from exc
        self.data, self.commit, self.payload = data, commit, digest.hex()
        module = nativecore.core()
        self.native = None if module is None else module.Index(data)

    def row(self, ino: int) -> tuple[int, ...]:
        if not 1 <= ino <= self.count:
            raise Damaged(f"inode {ino} is outside the node table")
        found = NODE.unpack_from(self.data, HEADER.size + (ino - 1) * NODE.size)
        if found[3] >= len(_KINDS):
            raise Damaged(f"inode {ino} is neither a file nor a folder")
        return found

    def name(self, row: tuple[int, ...]) -> bytes:
        at, length = row[1], row[2]
        if not rule.inside(at, length, self.names_len):
            raise Damaged("a name lies outside its section")
        return bytes(self.data[self.names_at + at:self.names_at + at + length])

    def children(self, row: tuple[int, ...]) -> range:
        count, first = row[5], row[6]
        if not rule.children_inside(first, count, self.count):
            raise Damaged("children lie outside the node table")
        return range(first, first + count)

    def child(self, parent: int, name: bytes) -> int | None:
        """Binary search among the children of `parent`."""
        if self.native is not None:
            with _checked():
                found: int | None = self.native.child(parent, name)
            return found
        span = self.children(self.row(parent))
        return rule.search(lambda row: self.name(self.row(row)), name, span.start, span.stop)

    def entry(self, path: str, ino: int) -> FileEntry:
        row = self.row(ino)
        if self.native is not None:
            with _checked():
                digest_of, blocks_of, type_of, kind_of, found = self.native.entry(ino)
            return FileEntry(path, row[8], digest_of, type_of, kind_of, tuple(Piece(*piece) for piece in found), blocks_of)
        at, end = self.entries_at + row[9], self.entries_at + self.entries_len

        def take(length: int) -> bytes:
            nonlocal at
            if not rule.inside(at, length, end):
                raise Damaged("an entry lies outside its section")
            out, at = bytes(self.data[at:at + length]), at + length
            return out

        def text() -> str:
            return take(struct.unpack("<H", take(2))[0]).decode("utf-8")

        def optional() -> str | None:
            return take(32).hex() if take(1) != b"\x00" else None

        digest, blocks, kind_of_type, kind = take(32).hex(), optional(), text(), text()
        pieces = []
        for _ in range(struct.unpack("<I", take(4))[0]):
            raw, offset, size = _PIECE.unpack(take(_PIECE.size))
            pieces.append(Piece(raw.hex(), offset, size, text(), optional()))
        return FileEntry(path, row[8], digest, kind_of_type, kind, tuple(pieces), blocks)


class _Values(ValuesView[FileEntry]):
    _mapping: IndexFiles

    def __iter__(self) -> Iterator[FileEntry]:
        return (self._mapping._reader.entry(path, ino) for path, ino in self._mapping._walk())


class _Items(ItemsView[str, FileEntry]):
    _mapping: IndexFiles

    def __iter__(self) -> Iterator[tuple[str, FileEntry]]:
        return ((path, self._mapping._reader.entry(path, ino)) for path, ino in self._mapping._walk())


class IndexFiles(Mapping[str, FileEntry]):
    """`Snapshot.files` over the index: an entry is decoded when it is asked for."""

    def __init__(self, reader: _Reader) -> None:
        self._reader = reader

    def _find(self, path: str) -> int | None:
        ino = ROOT
        for part in path.split("/"):
            found = self._reader.child(ino, part.encode("utf-8", "surrogatepass"))
            if found is None:
                return None
            ino = found
        return ino if _KINDS[self._reader.row(ino)[3]] == FILE else None

    def __getitem__(self, path: str) -> FileEntry:
        ino = self._find(path)
        if ino is None:
            raise KeyError(path)
        return self._reader.entry(path, ino)

    def __contains__(self, path: object) -> bool:
        return isinstance(path, str) and self._find(path) is not None

    def _walk(self) -> Iterator[tuple[str, int]]:
        """(path, inode) of every file, without searching for any: what goes through all entries must not look each one up."""
        paths = {ROOT: ""}
        for ino in range(2, self._reader.count + 1):  # a parent always comes before its children
            row = self._reader.row(ino)
            if row[0] not in paths:
                raise Damaged(f"inode {ino} lies in no folder before it")
            path = paths[row[0]] + self._reader.name(row).decode("utf-8")
            if _KINDS[row[3]] == DIR:
                paths[ino] = path + "/"
            else:
                yield path, ino

    def __iter__(self) -> Iterator[str]:
        return (path for path, _ino in self._walk())

    def values(self) -> ValuesView[FileEntry]:
        return _Values(self)

    def items(self) -> ItemsView[str, FileEntry]:
        return _Items(self)

    def __len__(self) -> int:
        return int(self._reader.files)


class IndexTree:
    """Answers what `Tree` answers, from the mapped index."""

    def __init__(self, reader: _Reader) -> None:
        self._reader, self.timestamp, self.commit = reader, reader.timestamp, reader.commit
        self._nodes: dict[int, Node] = {}
        self._asked: dict[int, int] = {}  # folder -> names looked up in it so far
        self._names: dict[int, dict[str, int]] = {}  # folders asked often: their names, read once

    def _path(self, ino: int) -> str:
        parts: list[str] = []
        while ino != ROOT:
            row = self._reader.row(ino)
            parts.append(self._reader.name(row).decode("utf-8"))
            if not 1 <= row[0] < ino:
                raise Damaged("a parent does not come before its child")
            ino = row[0]
        return "/".join(reversed(parts))

    def node(self, ino: int) -> Node | None:
        found = self._nodes.get(ino)
        if found is None and 1 <= ino <= self._reader.count:
            row = self._reader.row(ino)
            kind = _KINDS[row[3]]
            entry = self._reader.entry(self._path(ino), ino) if kind == FILE else None
            found = Node(ino, row[0], self._reader.name(row).decode("utf-8"), kind, row[8] if entry else 0, entry,
                         tuple(self._reader.children(row)))
            self._nodes[ino] = found
        return found

    def lookup(self, parent: int, name: str) -> int | None:
        if not names.good_name(name) or not 1 <= parent <= self._reader.count:
            return None
        if self._reader.native is not None:  # searching there costs less than keeping the names
            return self._reader.child(parent, name.encode("utf-8", "surrogatepass"))
        known = self._names.get(parent)
        if known is None:
            asked = self._asked.get(parent, 0) + 1
            if asked <= SEARCHES:  # a mount that reads a few files never decodes a whole folder
                self._asked[parent] = asked
                return self._reader.child(parent, name.encode("utf-8", "surrogatepass"))
            known = self._names[parent] = {found: child for found, child, _kind in self.readdir(parent)}
        return known.get(name)

    def readdir(self, ino: int, offset: int = 0, count: int = 1 << 30) -> list[tuple[str, int, str]]:
        if not 1 <= ino <= self._reader.count:
            return []
        out = []
        for child in self._reader.children(self._reader.row(ino))[offset:offset + count]:
            row = self._reader.row(child)
            out.append((self._reader.name(row).decode("utf-8"), child, _KINDS[row[3]]))
        return out

    def __len__(self) -> int:
        return int(self._reader.count)

    def total_size(self) -> int:
        return int(self._reader.total)

    @property
    def compiled_data(self) -> Any | None:
        """The bytes of the index where the compiled core reads them, for a compiled adapter."""
        return None if self._reader.native is None else self._reader.data

    def case_collisions(self, fold: Callable[[str], str] = str.casefold) -> list[tuple[str, str]]:
        if not self._reader.collisions and fold is str.casefold:
            return []
        found: list[tuple[str, str]] = []
        for ino in range(1, self._reader.count + 1):
            seen: dict[str, str] = {}
            for name, _child, _kind in self.readdir(ino):
                if (key := fold(name)) in seen:
                    found.append((seen[key], name))
                seen[key] = name
        return found


class MountIndex:
    """An opened index: `snapshot()` and `tree()` share one mapping, which lives as long as they do."""

    def __init__(self, data: Any, commit: str, check_payload: bool = True) -> None:
        self._reader = _Reader(data, commit, check_payload)

    @classmethod
    def open(cls, path: Path, commit: str, check_payload: bool = True) -> MountIndex:
        with open(path, "rb") as handle:
            try:
                data = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
            except ValueError as exc:  # an empty file cannot be mapped
                raise Damaged("the file is empty") from exc
        return cls(data, commit, check_payload)

    @property
    def clean(self) -> tuple[str, ...]:
        return self._reader.clean

    @property
    def payload(self) -> str:
        return self._reader.payload

    def snapshot(self, requested: str) -> Snapshot:
        return Snapshot(self._reader.commit, requested, self._reader.timestamp, IndexFiles(self._reader),
                        self._reader.verified, self._reader.parents)

    def tree(self) -> IndexTree:
        return IndexTree(self._reader)
