"""The compiled core writes and reads the mount index exactly as the Python code does."""
from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from av_driver.core import config, nativecore
from av_driver.errors import DriverError
from av_driver.fs import mountindex
from av_driver.fs.tree import ROOT, Tree
from av_sdk.storage import FileEntry, Piece, Snapshot

pytest.importorskip("av_driver._core", reason="the compiled core was not built here")

COMMIT = "c" * 64
digests = st.binary(min_size=32, max_size=32).map(bytes.hex)
names = st.text(st.sampled_from(["a", "b", "A", ".", "-", "é", "☃", "\U0001f600", " "]), min_size=1, max_size=4).filter(
    lambda n: n not in (".", ".."))


@st.composite
def snapshots(draw):
    paths = draw(st.lists(st.lists(names, min_size=1, max_size=3).map("/".join), max_size=12, unique=True))
    kept = [p for p in paths if not any(other.startswith(p + "/") for other in paths)]  # no file that is also a folder
    files = {}
    for path in kept:
        pieces = tuple(Piece(draw(digests), draw(st.integers(0, 2**63)), draw(st.integers(0, 2**63)), draw(st.text(max_size=3)),
                             draw(st.none() | digests)) for _ in range(draw(st.integers(0, 2))))
        files[path] = FileEntry(path, draw(st.integers(0, 2**62)), draw(digests), draw(st.sampled_from(["file", "layered"])),
                                draw(st.text(max_size=5)), pieces, draw(st.none() | digests))
    return Snapshot(COMMIT, "main", draw(st.floats(0, 2e9)), files, draw(st.booleans()),
                    tuple(draw(st.lists(digests, max_size=2))))


def both(monkeypatch, act):
    """`act()` with each core, as (python, native)."""
    out = []
    for choice in ("python", "native"):
        monkeypatch.setenv(nativecore.VARIABLE, choice)
        out.append(act())
    return out


def answers(data: bytes):
    opened = mountindex.MountIndex(data, COMMIT)
    shot, tree = opened.snapshot("main"), opened.tree()
    walked = []
    folders = [ROOT]
    while folders:
        ino = folders.pop()
        for name, child, kind in tree.readdir(ino):
            walked.append((ino, name, child, kind, tree.lookup(ino, name), tree.node(child)))
            if kind == "dir":
                folders.append(child)
        assert tree.lookup(ino, "no such name") is None
    return (dict(shot.files), list(shot.files.items()), walked, len(tree), tree.total_size(), shot.parents, shot.verified,
            opened.clean, opened.payload)


@settings(max_examples=150, deadline=None)
@given(snapshots())
def test_both_cores_write_the_same_bytes_and_give_the_same_answers(shot):
    with pytest.MonkeyPatch.context() as monkeypatch:
        tree = Tree.from_snapshot(shot)
        python, native = both(monkeypatch, lambda: mountindex.build(shot, tree, clean=("posix",)))
        assert python == native
        first, second = both(monkeypatch, lambda: answers(python))
        assert first == second and first[0] == dict(shot.files)


@settings(max_examples=300, deadline=None)
@given(snapshots(), st.data())
def test_both_cores_refuse_or_read_a_damaged_index_alike(shot, data):
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv(nativecore.VARIABLE, "python")
        content = bytearray(mountindex.build(shot, Tree.from_snapshot(shot)))
        for _ in range(data.draw(st.integers(1, 4))):
            content[data.draw(st.integers(40, len(content) - 1))] = data.draw(st.integers(0, 255))

        def act():
            try:
                opened = mountindex.MountIndex(bytes(content), COMMIT, check_payload=False)
                tree = opened.tree()
                found = []
                for name, child, kind in tree.readdir(ROOT, count=8):
                    found.append((name, child, kind, tree.lookup(ROOT, name), tree.node(child)))
                return found, list(opened.snapshot("main").files.items())[:8]
            except ValueError as error:  # `Damaged`, or bytes that are no text
                return type(error).__name__ in ("Damaged", "UnicodeDecodeError")

        python, native = both(monkeypatch, act)
        assert python == native or (python is True and native is True)


@pytest.mark.parametrize("name", ["not a digest", "AB" * 32, "ab" * 31])
def test_what_the_format_cannot_hold_is_refused_by_both(monkeypatch, name):
    shot = Snapshot(COMMIT, "main", 0.0, {"a": FileEntry("a", 1, name, "file", "whole", ())})
    tree = Tree.from_snapshot(shot)

    def act():
        with pytest.raises(ValueError, match="not a digest"):
            mountindex.build(shot, tree)
        return True

    assert both(monkeypatch, act) == [True, True]


def test_the_core_is_chosen_by_variable_then_setting(monkeypatch):
    monkeypatch.delenv(nativecore.VARIABLE, raising=False)
    assert nativecore.core() is nativecore.built() and nativecore.describe() == ("native", "built")
    config.configure(sets={"core": "python"})
    assert nativecore.core() is None and nativecore.describe() == ("python", "chosen")
    monkeypatch.setenv(nativecore.VARIABLE, "native")
    assert nativecore.core() is not None and nativecore.describe() == ("native", "chosen")
    monkeypatch.setattr(nativecore, "built", lambda: None)
    with pytest.raises(DriverError, match="not built"):
        nativecore.core()
    assert nativecore.describe() == ("python", "the compiled core was not built here")
    monkeypatch.setenv(nativecore.VARIABLE, "auto")
    assert nativecore.core() is None
    monkeypatch.setenv(nativecore.VARIABLE, "fast")
    with pytest.raises(DriverError, match="one of auto"):
        nativecore.core()


def test_without_the_module_nothing_is_imported(monkeypatch):
    import sys

    import av_driver

    monkeypatch.delattr(av_driver, "_core")
    monkeypatch.setitem(sys.modules, "av_driver._core", None)
    assert nativecore.built() is None


def test_a_damaged_config_file_leaves_the_choice_to_auto(monkeypatch):
    monkeypatch.delenv(nativecore.VARIABLE, raising=False)

    def broken():
        raise DriverError("validation", "damaged")

    monkeypatch.setattr(config, "load", broken)
    assert nativecore.choice() == "auto"


def test_every_refusal_of_the_compiled_reader(monkeypatch):
    core = nativecore.built()
    shot = Snapshot(COMMIT, "main", 0.0, {"d/a": FileEntry("d/a", 1, "a" * 64, "file", "whole",
                                                           (Piece("b" * 64, 0, 1, "p", "c" * 64),), "d" * 64)})
    monkeypatch.setenv(nativecore.VARIABLE, "python")
    good = mountindex.build(shot, Tree.from_snapshot(shot))
    rows = mountindex.HEADER.size
    size = mountindex.NODE.size

    def broken(at, value):
        data = bytearray(good)
        data[at:at + len(value)] = value
        return bytes(data)

    huge = (2**62).to_bytes(8, "little")
    for data, why in ((good[:100], "shorter than a header"), (broken(0, b"NOPE"), "not an index"),
                      (broken(40, huge), "outside the file"), (broken(40, bytes(8)), "outside the file"),
                      (broken(72, huge), "outside the file")):
        with pytest.raises(ValueError, match=why):
            core.Index(data)
    index = core.Index(good)
    reader = mountindex._Reader(good, COMMIT, True)
    assert [index.row(ino) for ino in (1, 2, 3)] == [reader.row(ino) for ino in (1, 2, 3)]
    for ino in (0, 4):
        with pytest.raises(ValueError, match="outside the node table"):
            index.row(ino)
    with pytest.raises(ValueError, match="neither a file nor a folder"):
        core.Index(broken(rows + 2 * size + 10, b"\x07")).row(3)
    with pytest.raises(ValueError, match="name lies outside"):
        core.Index(broken(rows + size + 4, b"\xff\xff\xff\x7f")).child(1, "d")
    for at, value in ((rows + 12, b"\xff\xff\xff\x7f"), (rows + 16, bytes(4))):
        with pytest.raises(ValueError, match="children lie outside"):
            core.Index(broken(at, value)).child(1, "d")
    for at, value in ((rows + 2 * size + 32, huge), (rows + 2 * size + 32, (1 << 20).to_bytes(8, "little"))):
        with pytest.raises(ValueError, match="entry lies outside"):
            core.Index(broken(at, value)).entry(3)


def test_what_is_too_long_or_no_text_is_refused_by_the_compiled_writer():
    core = nativecore.built()
    long = "n" * 70_000

    def entry(**changed):
        fields = {"path": "a", "size": 1, "hash": "a" * 64, "type": "file", "kind": "whole", "pieces": (), **changed}
        return FileEntry(**fields)

    for path, found, why in (("a", entry(type=long), "too long"), (long, entry(), "too long"),
                             ("a", entry(hash="g" * 64), "not a digest"), ("a", entry(hash="a" * 63), "not a digest")):
        with pytest.raises(ValueError, match=why):
            core.index_build(COMMIT, 0.0, [(path, found)], "{}")
    with pytest.raises(UnicodeEncodeError):
        core.index_build(COMMIT, 0.0, [("\udc80", entry())], "{}")


def test_sizes_that_add_past_64_bits_stop_at_the_largest_number(monkeypatch):
    files = {name: FileEntry(name, 2**63, "0" * 64, "file", "", (), None) for name in ("a", "b", "c")}
    shot = Snapshot(COMMIT, "main", 0.0, files, False, ())
    tree = Tree.from_snapshot(shot)
    python, native = both(monkeypatch, lambda: mountindex.build(shot, tree, clean=("posix",)))
    assert python == native and mountindex.MountIndex(python, COMMIT).tree().total_size() == 2**64 - 1
