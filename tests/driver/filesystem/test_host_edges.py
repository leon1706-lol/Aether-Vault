"""Entries that do not exist in the virtual parts of a mount, and hot copies that cannot be built or read."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from av_driver.errors import DriverError
from av_driver.fs import host as host_mod
from av_driver.fs.tree import ROOT
from tests.driver.filesystem.test_host import mount  # noqa: F401  (fixture)


def test_entries_that_do_not_exist(mount):  # noqa: F811
    host, _ = mount
    with pytest.raises(DriverError, match="not a file of this version"):
        host.provenance_of(host.lookup(ROOT, "models"))
    assert host._virtual_node(host_mod.VIRTUAL | 9999) is None
    assert host._virtual(5, "x") is None
    with pytest.raises(DriverError):
        host.lookup(host_mod.MEMBER | 4242, "x")


def test_a_hot_copy_that_cannot_be_used_is_forgotten(mount, tmp_path):  # noqa: F811
    host, _ = mount
    entry = host.node(host.lookup(ROOT, "README.md")).entry

    def fail(*args):
        raise OSError("disk full")

    host.hot = SimpleNamespace(dir=tmp_path, build=fail)
    host._hot_copies[entry.hash] = None
    host._build_hot_copy(entry)
    assert entry.hash not in host._hot_copies
    host._hot_copies[entry.hash] = tmp_path / "gone"
    handle = host.open(host.lookup(ROOT, "README.md"))
    assert host.read(handle, 0, 5) == b"hello"
    host.hot = None
