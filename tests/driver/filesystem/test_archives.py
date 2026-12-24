"""Archives shown as folders: members read at any offset, only what may be shown, and only with `--archives`."""
from __future__ import annotations

import hashlib
import io
import os
import tarfile
import zipfile

import pytest

from av_driver.errors import DriverError
from av_driver.fs import archives
from av_driver.fs.manager import MountManager
from av_sdk import storage

from .test_manager import FakeAdapter, commit_all, home, repo, spec  # noqa: F401

BIG = os.urandom(200_000) + bytes(9_000_000) + os.urandom(100_000)


def entry_of(data: bytes, path: str) -> tuple[storage.FileEntry, archives.Archives]:
    entry = storage.FileEntry(path, len(data), str(hash(data)), "", "whole", ())
    return entry, archives.Archives(lambda _e, offset, length: data[offset:offset + length])


def zipped(members: dict[str, bytes], method=zipfile.ZIP_DEFLATED) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", method) as made:
        for name, content in members.items():
            made.writestr(name, content)
    return out.getvalue()


def tarred(members: dict[str, bytes], link: str | None = None) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as made:
        for name, content in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            made.addfile(info, io.BytesIO(content))
        if link:
            info = tarfile.TarInfo("link")
            info.type, info.linkname = tarfile.SYMTYPE, link
            made.addfile(info)
    return out.getvalue()


def test_members_of_zip_and_tar_read_the_same_at_any_offset():
    members = {"a.txt": b"alpha", "d/big.bin": BIG, "d/e/empty": b""}
    for data, path in ((zipped(members), "x.zip"), (zipped(members, zipfile.ZIP_STORED), "s.zip"), (tarred(members, "/etc"), "x.tar")):
        entry, found = entry_of(data, path)
        index = found.index(entry)
        assert index is found.index(entry)
        assert sorted(index.folders[()]) == ["a.txt", "d"] and sorted(index.folders[("d",)]) == ["big.bin", "e"]
        big = index.members[("d", "big.bin")]
        for offset, length in ((0, 10), (5_000_000, 70_000), (100, 20), (len(BIG) - 5, 50), (len(BIG), 4)):
            assert found.read(entry, big, offset, length) == BIG[offset:offset + length], (path, offset)
        assert found.read(entry, index.members[("a.txt",)], 0, 100) == b"alpha"
        assert found.read(entry, index.members[("d", "e", "empty")], 0, 10) == b""


def test_archives_that_may_not_be_shown():
    encrypted = bytearray(zipped({"a": b"x" * 10}, zipfile.ZIP_STORED))
    for at, mark in ((0, b"PK\x03\x04"), (encrypted.index(b"PK\x01\x02"), b"PK\x01\x02")):
        encrypted[at + (6 if mark == b"PK\x03\x04" else 8)] |= 1
    cases = {
        "leave its folder": zipped({"../up": b"1"}),
        "encrypted": bytes(encrypted),
        "compression other": zipped({"a": b"1" * 100}, zipfile.ZIP_BZIP2),
        "implausibly": zipped({"bomb": bytes(3_000_000)}),
        "file and a folder": zipped({"a": b"1", "a/b": b"2"}),
        "not a readable": b"PK nonsense" * 20,
    }
    for reason, data in cases.items():
        entry, found = entry_of(data, "x.zip")
        with pytest.raises(DriverError, match=reason):
            found.index(entry)
    for reason, data in (("leave its folder", tarred({"/abs": b"1"})), ("appears twice", tarred_twice()),
                         ("not a readable", b"garbage" * 100)):
        entry, found = entry_of(data, "x.tar")
        with pytest.raises(DriverError, match=reason):
            found.index(entry)


def tarred_twice() -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as made:
        for _ in range(2):
            info = tarfile.TarInfo("same")
            info.size = 1
            made.addfile(info, io.BytesIO(b"1"))
    return out.getvalue()


def test_a_damaged_member_is_reported(monkeypatch):
    data = bytearray(zipped({"a": os.urandom(5000)}))
    entry, found = entry_of(bytes(data), "x.zip")
    member = found.index(entry).members[("a",)]
    data[0] = 0
    _e, broken = entry_of(bytes(data), "x.zip")
    with pytest.raises(DriverError, match="no local header"):
        broken.read(entry, member, 0, 10)
    garbled = bytearray(zipped({"a": b"ab" * 5000}))
    garbled[31:45] = b"\xff" * 14
    _e, broken = entry_of(bytes(garbled), "x.zip")
    with pytest.raises(DriverError, match="damaged"):
        broken.read(entry, member, 0, 5000)


def test_a_mount_shows_archive_folders_only_when_asked(home, repo):  # noqa: F811
    (repo / "data.tar").write_bytes(tarred({"in/one.txt": b"one\n"}))
    (repo / "pack.zip").write_bytes(zipped({"two.txt": b"two\n" * 100}))
    commit_all(repo, "archives", "data.tar", "pack.zip")
    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=5)
    record = manager.mount(spec(home, repo, "plain"))
    host = adapter.hosts[record["path"]]
    assert "data.tar.contents" not in [n for n, _i, _k in host.readdir(1)]
    with pytest.raises(DriverError):
        host.lookup(1, "data.tar.contents")
    manager.unmount("plain")
    record = manager.mount(spec(home, repo, archives=True))
    host = adapter.hosts[record["path"]]
    names = [n for n, _i, _k in host.readdir(1)]
    assert "data.tar.contents" in names and "pack.zip.contents" in names and "a.txt.contents" not in names
    folder = host.lookup(1, "data.tar.contents")
    assert host.getattr(folder).kind == "dir" and [n for n, _i, _k in host.readdir(folder)] == ["in"]
    inner = host.lookup(folder, "in")
    assert [(n, k) for n, _i, k in host.readdir(inner)] == [("one.txt", "file")]
    one = host.lookup(inner, "one.txt")
    assert host.getattr(one).size == 4 and host.lookup(inner, "one.txt") == one
    handle = host.open(one)
    assert host.read(handle, 0, 100) == b"one\n" and host.read(handle, 1, 2) == b"ne"
    host.release(handle)
    two = host.lookup(host.lookup(1, "pack.zip.contents"), "two.txt")
    handle = host.open(two)
    assert host.read(handle, 4, 8) == b"two\ntwo\n"
    host.release(handle)
    assert {f["path"] for f in manager.receipt("m")["files"]} >= {"data.tar", "pack.zip"}
    for parent, name in ((folder, "nope"), (1, "a.txt.contents"), (1, "nope.zip.contents"), (1 << 49 | 999, "x")):
        with pytest.raises(DriverError):
            host.lookup(parent, name)
    assert host.node(1 << 49 | 999) is None
    manager.unmount("m")
    with pytest.raises(DriverError, match="read-only mount"):
        manager.mount(spec(home, repo, archives=True, mode="overlay"))


@pytest.mark.parametrize("compression", [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED])
def test_a_member_that_does_not_match_its_checksum_is_an_error(compression):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", compression) as opened:
        opened.writestr("a.txt", b"abcdefgh" * 100)
    body = bytearray(data.getvalue())
    body[body.index(b"PK\x01\x02") + 16] ^= 1  # the checksum in the central directory
    body = bytes(body)
    digest = hashlib.sha256(body).hexdigest()
    entry = storage.FileEntry("x.zip", len(body), digest, "artifact", "whole", (storage.Piece(digest, 0, len(body)),))
    found = archives.Archives(lambda _entry, offset, length: body[offset:offset + length])
    member = found.index(entry).members[("a.txt",)]
    with pytest.raises(DriverError, match="checksum"):
        found.read(entry, member, 0, 800)
