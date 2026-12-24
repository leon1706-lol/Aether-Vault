"""A large file opened for writing is copied block by block, only as far as needed, and reads like a full copy."""
from __future__ import annotations

import os
import random
from pathlib import Path

import pytest

from av_driver.errors import DriverError
from av_driver.fs import lazyfile

BLOCK = 64


def base_of(content: bytes, asked: list):
    def read(offset: int, length: int) -> bytes:
        asked.append((offset, length))
        return content[offset:offset + length]
    return read


def opened(path: Path) -> int:
    return os.open(path, os.O_RDWR | getattr(os, "O_BINARY", 0))


def test_one_byte_copies_one_block_and_a_crash_loses_only_unsynced_writes(tmp_path):
    content = bytes(range(256)) * 4
    asked: list = []
    made = lazyfile.LazyFile.create(tmp_path / "1", "a", "h", len(content), BLOCK)
    fd = opened(tmp_path / "1")
    try:
        assert made.write(fd, 100, b"X", base_of(content, asked)) == 1
        assert asked == [(64, 64)]
        assert made.read(fd, 98, 5, base_of(content, asked)) == content[98:100] + b"X" + content[101:103]
        assert lazyfile.LazyFile.load(tmp_path / "1").present == set()  # not synced yet: the list may only lag
        made.sync(fd)
    finally:
        os.close(fd)
    again = lazyfile.LazyFile.load(tmp_path / "1")
    assert again.present == {1} and again.limit == len(content) and again.block == BLOCK


def test_random_writes_cuts_and_reads_equal_a_full_copy(tmp_path):
    source = random.Random(7)
    for round_ in range(60):
        content = source.randbytes(source.randrange(1, 600))
        model = bytearray(content)
        data = tmp_path / str(round_)
        made = lazyfile.LazyFile.create(data, "a", "h", len(content), BLOCK)
        base = base_of(content, [])
        fd = opened(data)
        try:
            for _ in range(30):
                kind = source.randrange(5)
                if kind == 0:
                    size = source.randrange(700)
                    made.truncate(fd, size)
                    model = model[:size] + bytearray(max(0, size - len(model)))
                elif kind == 1:
                    made.sync(fd)
                    os.close(fd)
                    made = lazyfile.LazyFile.load(data)
                    fd = opened(data)
                elif kind == 2:
                    offset, chunk = source.randrange(700), source.randbytes(source.randrange(0, 200))
                    made.write(fd, offset, chunk, base)
                    if chunk:
                        model += bytearray(max(0, offset - len(model)))
                        model[offset:offset + len(chunk)] = chunk
                else:
                    offset, length = source.randrange(700), source.randrange(200)
                    assert made.read(fd, offset, length, base) == bytes(model[offset:offset + length]), (round_, offset, length)
        finally:
            os.close(fd)
        before = data.stat().st_mtime_ns
        made.complete(base)
        assert data.read_bytes() == bytes(model), round_
        assert data.stat().st_mtime_ns == before and not lazyfile.sidecar(data).exists()


def test_damage_is_an_error_and_never_other_data(tmp_path):
    made = lazyfile.LazyFile.create(tmp_path / "1", "a", "h", 100, BLOCK)
    with pytest.raises(DriverError):
        made.complete(lambda offset, length: b"short")
    lazyfile.sidecar(tmp_path / "1").write_bytes(b"{torn")
    with pytest.raises(DriverError):
        lazyfile.LazyFile.load(tmp_path / "1")
    (tmp_path / "2").write_bytes(b"x")
    assert lazyfile.LazyFile.load(tmp_path / "2") is None
