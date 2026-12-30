"""The mapped mount index answers exactly what the tree it was built from answers, and a damaged one is refused."""
from __future__ import annotations

import hashlib

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from av_driver.core import nativecore
from av_driver.fs import mountindex
from av_driver.fs.tree import DIR, ROOT, Tree
from av_sdk.storage import FileEntry, Piece, Snapshot

COMMIT = "c" * 64


def entry(path: str, size: int, layered: bool = False) -> FileEntry:
    digest = hashlib.sha256(path.encode()).hexdigest()
    pieces = (Piece(digest, 0, size),)
    if layered:
        half = size // 2
        pieces = (Piece(digest, 0, half, "a", digest), Piece(digest[::-1], half, size - half, "b"))
    return FileEntry(path, size, digest, "model" if layered else "file", "layers" if layered else "whole", pieces,
                     digest if layered else None)


def snapshot(*paths: str) -> Snapshot:
    return Snapshot(COMMIT, "main", 1234.5, {p: entry(p, 10 + n, n % 3 == 0) for n, p in enumerate(paths)},
                    True, ("a" * 64, "b" * 64))


def opened(shot: Snapshot, tmp_path) -> mountindex.MountIndex:
    path = tmp_path / "index"
    path.write_bytes(mountindex.build(shot, Tree.from_snapshot(shot)))
    return mountindex.MountIndex.open(path, COMMIT)


def same(shot: Snapshot, index: mountindex.MountIndex) -> None:
    tree, mapped, found = Tree.from_snapshot(shot), index.tree(), index.snapshot("main")
    assert len(mapped) == len(tree) and mapped.timestamp == tree.timestamp and mapped.commit == tree.commit
    assert mapped.total_size() == sum(e.size for e in shot.files.values())
    assert sorted(found.files) == sorted(shot.files) and len(found.files) == len(shot.files)
    assert dict(found.files) == dict(shot.files)
    assert (found.commit, found.timestamp, found.parents, found.verified) == (shot.commit, shot.timestamp, shot.parents, True)
    for ino in range(0, len(tree) + 2):
        node = tree.node(ino)
        assert mapped.node(ino) == node
        assert mapped.readdir(ino) == tree.readdir(ino) and mapped.readdir(ino, 1, 2) == tree.readdir(ino, 1, 2)
        if node is None:
            continue
        for name, child, _ in tree.readdir(ino):
            assert mapped.lookup(ino, name) == child == tree.lookup(ino, name)
        for name in ("", ".", "..", "a/b", "no such name", node.name + "x"):
            assert mapped.lookup(ino, name) == tree.lookup(ino, name)
    assert mapped.case_collisions() == tree.case_collisions()
    assert mapped.case_collisions(str.upper) == tree.case_collisions(str.upper)


def test_it_answers_what_the_tree_answers(tmp_path):
    shot = snapshot("a.txt", "A.txt", "dir/b.bin", "dir/sub/c", "dir/z", "zz/é.dat", "e/f/g/h")
    index = opened(shot, tmp_path)
    same(shot, index)
    assert "dir/b.bin" in index.snapshot("main").files and "dir" not in index.snapshot("main").files
    assert index.snapshot("main").entry("dir/nope") is None and index.snapshot("main").entry("dir") is None
    assert 3 not in index.snapshot("main").files and index.tree().lookup(99, "a") is None
    assert index.tree().readdir(99) == []


def test_an_empty_version_has_an_index(tmp_path):
    same(snapshot(), opened(snapshot(), tmp_path))


NAMES = st.text(st.characters(blacklist_characters="/\x00", blacklist_categories=("Cs", "Cc")), min_size=1, max_size=6) \
    .filter(lambda n: n not in (".", "..") and "\\" not in n)


@settings(max_examples=60, deadline=None)
@given(st.lists(st.lists(NAMES, min_size=1, max_size=3), max_size=12))
def test_any_tree(tmp_path_factory, parts):
    paths: list[str] = []
    for path in ("/".join(p) for p in parts):
        if not any(path == q or path.startswith(q + "/") or q.startswith(path + "/") for q in paths):
            paths.append(path)
    shot = snapshot(*paths)
    try:
        Tree.from_snapshot(shot)
    except ValueError:
        return
    same(shot, opened(shot, tmp_path_factory.mktemp("index")))


def test_what_has_no_place_is_not_written():
    shot = Snapshot("not-hex", "x", 0.0, {})
    with pytest.raises(ValueError):
        mountindex.build(shot, Tree.from_snapshot(shot))
    bad = Snapshot(COMMIT, "x", 0.0, {"f": FileEntry("f", 1, "XY", "file", "whole", ())})
    with pytest.raises(ValueError):
        mountindex.build(bad, Tree.from_snapshot(bad))


def test_damage_is_refused(tmp_path):
    shot = snapshot("a", "d/b", "d/c")
    data = mountindex.build(shot, Tree.from_snapshot(shot))
    path = tmp_path / "index"

    def refused(content: bytes, commit: str = COMMIT) -> None:
        path.write_bytes(content)
        with pytest.raises(mountindex.Damaged):
            index = mountindex.MountIndex.open(path, commit)
            index.tree().case_collisions(str.upper)
            dict(index.snapshot("x").files)

    for content in (b"", data[:20], b"XXXX" + data[4:], data[:-1], data + b"x"):
        refused(content)
    refused(data, "d" * 64)
    for at in range(mountindex.HEADER.size, len(data), 7):  # any changed payload byte
        refused(data[:at] + bytes([data[at] ^ 0xFF]) + data[at + 1:])


def test_no_offset_leads_outside_its_section(tmp_path):
    """With the digest not checked, a lying row is still caught before anything is read through it."""
    shot = snapshot("a", "d/b")
    data = bytearray(mountindex.build(shot, Tree.from_snapshot(shot)))
    path = tmp_path / "index"

    def rows(index: mountindex.MountIndex) -> None:
        tree, files = index.tree(), index.snapshot("x").files
        for ino in range(1, len(tree) + 1):
            tree.node(ino)
        list(files)
        files.get("a")

    for ino in range(1, 5):
        base = mountindex.HEADER.size + (ino - 1) * mountindex.NODE.size
        for field in (0, 4, 8, 12, 16, 32):  # parent, name at, name length, children, first child, entry at
            broken = bytearray(data)
            broken[base + field:base + field + 2] = b"\xff\x7f"
            path.write_bytes(bytes(broken))
            try:
                rows(mountindex.MountIndex.open(path, COMMIT, check_payload=False))
            except (mountindex.Damaged, KeyError, UnicodeDecodeError):
                pass


def test_every_refusal_names_what_is_wrong(tmp_path, monkeypatch):
    monkeypatch.setenv(nativecore.VARIABLE, "python")  # what the Python code itself does
    from av_driver.fs.tree import Node

    shot = snapshot("a", "b")

    class Odd(Tree):
        def __init__(self, children, missing):
            real = Tree.from_snapshot(shot)
            super().__init__(dict(real._nodes), real.timestamp, real.commit)
            self._nodes[ROOT] = Node(ROOT, ROOT, "", DIR, children=children)
            self.missing = missing

        def node(self, ino):
            return None if ino == self.missing else super().node(ino)

    with pytest.raises(ValueError, match="not contiguous"):
        mountindex.build(shot, Odd((2, 3), 2))
    with pytest.raises(ValueError, match="not next to each other"):
        mountindex.build(shot, Odd((3, 2), 0))
    upper = Snapshot(COMMIT, "x", 0.0, {"a": FileEntry("a", 1, "AB" * 32, "file", "whole", ())})
    with pytest.raises(ValueError, match="not a digest"):
        mountindex.build(upper, Tree.from_snapshot(upper))
    data = bytearray(mountindex.build(shot, Tree.from_snapshot(shot)))
    path = tmp_path / "index"
    data[data.index(b'{"parents"')] = ord("[")
    path.write_bytes(bytes(data))
    with pytest.raises(mountindex.Damaged, match="description"):
        mountindex.MountIndex.open(path, COMMIT, check_payload=False)
    path.write_bytes(mountindex.build(shot, Tree.from_snapshot(shot)))
    with pytest.raises(mountindex.Damaged, match="outside the node table"):
        mountindex.MountIndex.open(path, COMMIT)._reader.row(99)


def test_a_folder_asked_often_answers_the_same_from_its_names(monkeypatch):
    monkeypatch.setenv(nativecore.VARIABLE, "python")  # what the Python code itself does
    shot = snapshot(*(f"f{n:03d}" for n in range(mountindex.SEARCHES * 2)))
    tree, indexed = Tree.from_snapshot(shot), mountindex.MountIndex(mountindex.build(shot, Tree.from_snapshot(shot)),
                                                                   COMMIT).tree()
    for _turn in range(2):
        for name in [*shot.files, "absent", "..", "f000x"]:
            assert indexed.lookup(ROOT, name) == tree.lookup(ROOT, name)
    assert ROOT in indexed._names


def test_more_files_than_nodes_is_damage(tmp_path):
    shot = snapshot("a")
    data = bytearray(mountindex.build(shot, Tree.from_snapshot(shot)))
    data[52] = 255  # the high half of the file count
    with pytest.raises(mountindex.Damaged, match="outside the file"):
        mountindex.MountIndex(bytes(data), COMMIT, check_payload=False)
