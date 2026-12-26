"""A folder with 100,000 files, a file of 10,000 pieces, and many processes reading one mount."""
from __future__ import annotations

import hashlib
import subprocess
import sys
import time

from av_driver.fs.tree import ROOT
from av_sdk.storage import FileEntry, Piece, Snapshot
from tests.driver.filesystem.test_conformance import committed, mounted, plain_folder  # noqa: F401 - fixtures
from tests.driver.filesystem.test_host import entry, mount  # noqa: F401 - fixtures


def test_a_folder_with_100_000_files_is_listed_in_pages_without_reading_any(mount):  # noqa: F811
    host, source = mount
    some = hashlib.sha256(b"x").hexdigest()
    files = {f"many/{n:06d}": FileEntry(f"many/{n:06d}", 1, some, "file", "whole", (Piece(some, 0, 1),)) for n in range(100_000)}
    started = time.monotonic()
    big = type(host)(Snapshot("d" * 64, "main", 0.0, files), host.service)
    folder = big.lookup(ROOT, "many")
    names, at = [], 0
    while page := big.readdir(folder, at, 4096):
        names += [name for name, _ino, _kind in page]
        at += len(page)
    assert names == [f"{n:06d}" for n in range(100_000)] and source.reads == []
    assert time.monotonic() - started < 30  # the goal of one second is measured by the benchmarks


def test_a_file_of_10_000_pieces_reads_back_across_every_kind_of_boundary(mount):  # noqa: F811
    host, source = mount
    chunks = [b"%06d;" % n for n in range(10_000)]
    whole = b"".join(chunks)
    big = type(host)(Snapshot("e" * 64, "main", 0.0, {"f": entry("f", source, *chunks)}), host.service)
    handle = big.open(big.lookup(ROOT, "f"))
    for offset, length in ((0, 7), (3, 9), (7 * 5000 - 1, 2), (len(whole) - 5, 50), (7 * 100, 7 * 300)):
        assert big.read(handle, offset, length) == whole[offset:offset + length]
    big.release(handle)


READER = "import hashlib, sys; print(hashlib.sha256(open(sys.argv[1], 'rb').read()).hexdigest())"


def test_sixteen_processes_read_the_same_file_at_once(mounted):  # noqa: F811
    _manager, point, files, _repo = mounted
    want = hashlib.sha256(files["weights.pt"]).hexdigest()
    readers = [subprocess.Popen([sys.executable, "-I", "-c", READER, str(point / "weights.pt")], stdout=subprocess.PIPE, text=True)
               for _ in range(16)]
    try:
        assert [reader.communicate(timeout=300)[0].strip() for reader in readers] == [want] * 16
    finally:
        for reader in readers:
            reader.kill()
