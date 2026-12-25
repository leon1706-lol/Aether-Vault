"""Short files, path lists, an authority that cannot sign."""
from __future__ import annotations

import os

import pytest

from av_driver.errors import DriverError
from av_driver.fs import lazyfile
from av_driver.peer import identity


def test_a_read_past_the_end_of_an_upper_file_is_cut(tmp_path):
    (tmp_path / "f").write_bytes(b"abc")
    fd = os.open(tmp_path / "f", os.O_RDONLY | getattr(os, "O_BINARY", 0))
    try:
        assert lazyfile._pread(fd, 1, 10) == b"bc"
    finally:
        os.close(fd)


def test_a_list_of_addresses_is_stripped_one_by_one():
    pytest.importorskip("fsspec")
    from av_driver.integrations.fsspec import AvFileSystem

    assert AvFileSystem._strip_protocol(["av://p@main/a/", "av://p@main/b"]) == ["p@main/a", "p@main/b"]


def test_an_authority_that_cannot_sign_is_reported(tmp_path):
    for name in ("ca.crt", "ca.key"):
        (tmp_path / name).write_text("not a key")
    with pytest.raises(DriverError, match="cannot sign"):
        identity.make(tmp_path / "node", (tmp_path / "ca.crt", tmp_path / "ca.key"))
