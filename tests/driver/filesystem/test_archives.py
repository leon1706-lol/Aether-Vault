"""Archives shown as folders: members read at any offset, only what may be shown, and only with `--archives`."""
from __future__ import annotations

import hashlib
import io
import json
import os
import tarfile
import zipfile

import pytest
from click.testing import CliRunner

from av_cli.main import cli
from av_driver import api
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


def test_the_committer_stores_the_index_and_the_mount_uses_it(home, repo, monkeypatch):  # noqa: F811
    from av_engine import blocklist

    monkeypatch.setenv("AV_BLOCKLISTS", "on")
    monkeypatch.setattr(blocklist, "MIN_SIZE", 1000)
    (repo / "data.tar").write_bytes(tarred({"in/one.txt": b"one\n" * 400, "two": b"2"}))
    (repo / "pack.zip").write_bytes(zipped({"d/": b"", "d/three.txt": os.urandom(3000)}))
    (repo / "odd.zip").write_bytes(zipped({"a": b"1" * 5000}, zipfile.ZIP_BZIP2))
    config = repo / ".av" / "config"
    config.write_text(json.dumps({**json.loads(config.read_text(encoding="utf-8")), "lfs_threshold_mb": 0}), encoding="utf-8")
    commit_all(repo, "archives", "data.tar", "pack.zip", "odd.zip")

    def not_read(self, source):
        raise AssertionError("the stored index was not used")

    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=5)
    record = manager.mount(spec(home, repo, archives=True))
    host = adapter.hosts[record["path"]]
    with monkeypatch.context() as during:
        during.setattr(archives.Archives, "_tar", not_read)
        during.setattr(archives.Archives, "_zip", not_read)
        folder = host.lookup(1, "data.tar.contents")
        assert sorted(n for n, _i, _k in host.readdir(folder)) == ["in", "two"]
        one = host.lookup(host.lookup(folder, "in"), "one.txt")
        handle = host.open(one)
        assert host.read(handle, 0, 4) == b"one\n"
        host.release(handle)
        zipped_folder = host.lookup(1, "pack.zip.contents")
        assert [n for n, _i, _k in host.readdir(host.lookup(zipped_folder, "d"))] == ["three.txt"]
    with pytest.raises(DriverError, match="compression other"):  # nothing stored: the archive speaks for itself
        host.readdir(host.lookup(1, "odd.zip.contents"))
    manager.unmount("m")


def test_the_index_of_the_committer_matches_the_readers_own(tmp_path):
    from av_engine import blocklist

    for name, data in (("x.zip", zipped({"a": b"alpha", "d/b": b"b" * 100, "d/": b""})),
                       ("x.tar", tarred({"./a": b"alpha", "d/b": b"b" * 100}, "/etc"))):
        path = tmp_path / name
        path.write_bytes(data)
        entry, found = entry_of(data, name)
        assert archives.from_stored(blocklist.archive_index(path)) == list(found.index(entry).members.values())
    for name, data in (("e.zip", zipped({"a": b"1" * 100}, zipfile.ZIP_BZIP2)), ("broken.tar", b"garbage" * 100)):
        path = tmp_path / name
        path.write_bytes(data)
        assert blocklist.archive_index(path) is None


@pytest.mark.parametrize("rows", [None, {}, [1], [["a", 0, 1, 1, 0]], [[5, 0, 1, 1, 0, None]], [["a", -1, 1, 1, 0, None]],
                                  [["a", True, 1, 1, 0, None]], [["a", 0, 1, 1, 12, None]], [["../up", 0, 1, 1, 0, None]],
                                  [["a", 0, 1, 1, 0, "crc"]]])
def test_a_stored_index_that_is_not_as_it_should_be_is_ignored(rows):
    assert archives.from_stored(rows) is None


def test_a_chunked_archive_gets_a_list_only_when_it_can_be_indexed(tmp_path, monkeypatch):
    from av_engine import blocklist
    from av_cli import core

    monkeypatch.setenv("AV_BLOCKLISTS", "on")
    monkeypatch.setattr(blocklist, "MIN_SIZE", 1000)
    (tmp_path / ".av" / "objects").mkdir(parents=True)
    (tmp_path / ".av" / "config").write_text("{}", encoding="utf-8")
    chunks = [{"hash": "a" * 64, "size": 1, "offset": 0}]
    path = tmp_path / "x.tar"
    path.write_bytes(tarred({"a": b"alpha" * 1000}))
    digest = core._attach_blocklists(tmp_path, path, "b" * 64, path.stat().st_size, [], chunks)
    doc = blocklist.parse((tmp_path / ".av" / "objects" / digest[:2] / digest[2:]).read_bytes(), "b" * 64, path.stat().st_size)
    assert [row[0] for row in doc["archive"]] == ["a"]
    path.write_bytes(b"garbage" * 1000)
    assert core._attach_blocklists(tmp_path, path, "c" * 64, 7000, [], chunks) is None
    other = tmp_path / "x.bin"
    other.write_bytes(b"x" * 5000)
    assert core._attach_blocklists(tmp_path, other, "d" * 64, 5000, [], chunks) is None


def test_warming_keeps_the_member_list_of_older_versions(home, repo):  # noqa: F811
    """A version committed without stored lists: `cache warm --archives` reads each list once and mounts use it."""
    (repo / "data.tar").write_bytes(tarred({"d/one.txt": b"first", "two.txt": b"second"}))
    (repo / "broken.zip").write_bytes(b"not a zip at all")
    commit_all(repo, "archives", "data.tar", "broken.zip")
    repository = storage.open_repository(repo)
    found = api.cache_warm(repository, f"local:{repository.root}", "HEAD", archives=True)
    assert found["ok"] and found["indexed_archives"] == 1 and len(found["unreadable_archives"]) == 1
    entry = repository.resolve("HEAD").files["data.tar"]
    rows = archives.saved(entry.hash)
    assert [m.parts for m in archives.from_stored(rows)] == [("d", "one.txt"), ("two.txt",)]

    def never(_entry: object, offset: int, length: int) -> bytes:
        raise AssertionError("the list was read from the archive again")

    kept = archives.Archives(never, lambda e: archives.saved(e.hash))
    assert list(kept.index(entry).folders[()]) == ["d", "two.txt"]
    archives.saved_path(entry.hash).write_text("{damaged")
    assert archives.saved(entry.hash) is None
    archives.save(entry.hash, kept.index(entry))
    assert api.cache_clear() and archives.saved(entry.hash) is None
    out = CliRunner().invoke(cli, ["driver", "cache", "warm", "--repo", str(repo), "--archives", "--path", "data.tar"])
    assert out.exit_code == 0 and "1 archive lists kept." in out.output, out.output


def test_a_refusal_from_below_while_indexing_is_passed_on_as_it_is():
    entry, _ = entry_of(b"x" * 100, "a.zip")
    refused = DriverError("integrity_failed", "a piece did not match")

    def read(_entry, _offset, _length):
        raise refused

    with pytest.raises(DriverError) as caught:
        archives.Archives(read).index(entry)
    assert caught.value is refused


def test_zip64_records_and_utf8_names_are_read():
    name = "données/模型.bin"
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as made:
        with made.open(zipfile.ZipInfo(name), "w", force_zip64=True) as member:
            member.write(BIG)
    entry, found = entry_of(out.getvalue(), "z64.zip")
    big = found.index(entry).members[tuple(name.split("/"))]
    for offset, length in ((0, 16), (5_000_000, 70_000), (len(BIG) - 3, 10)):
        assert found.read(entry, big, offset, length) == BIG[offset:offset + length]
