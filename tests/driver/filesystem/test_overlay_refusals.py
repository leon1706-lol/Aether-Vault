"""What an editable folder refuses, and what a renamed folder carries along."""
from __future__ import annotations

import pytest

from av_driver.errors import DriverError
from av_driver.fs.tree import ROOT
from av_driver.rules import mountstate
from tests.driver.filesystem.test_overlay import TRUNC, W, env, names_of, read_all  # noqa: F401  (fixture)


def refused(says, call, *args):
    with pytest.raises(DriverError, match=says):
        call(*args)


def test_names_that_cannot_be_made_opened_or_removed(env):  # noqa: F811
    make, _, _ = env
    host = make()
    models = host.lookup(ROOT, "models")
    refused("cannot be created", host.mkdir, ROOT, ".av")
    refused("exists", host.mkdir, ROOT, "models")
    refused("not empty", host.rmdir, ROOT, "models")
    refused("not a folder", host.rmdir, ROOT, "README.md")
    refused("not a file", host.unlink, ROOT, "models")
    refused("not a file", host.open, models)
    refused("is not here", host.rename, ROOT, "nothing", ROOT, "x")
    refused("cannot be used", host.rename, ROOT, "README.md", ROOT, "README.md")
    refused("cannot be used", host.rename, ROOT, "models", models, "inside")
    refused("is not here", host.rename, ROOT, "README.md", host.lookup(models, "a.bin"), "x")
    refused("not an empty folder", host.rename, ROOT, "README.md", ROOT, "models")
    refused("is a file", host.rename, ROOT, "models", ROOT, "README.md")
    state, host.state = host.state, "unmounting"
    assert not mountstate.may_start_read(host.state)
    refused("being unmounted", host.open, host.lookup(ROOT, "README.md"))
    host.state = state


def test_a_renamed_folder_takes_its_files_modes_and_subfolders(env):  # noqa: F811
    make, _, _ = env
    host = make()
    models = host.lookup(ROOT, "models")
    host.chmod(host.lookup(models, "a.bin"), 0o755)
    host.mkdir(models, "made")
    host.mkdir(ROOT, "empty")
    host.rename(ROOT, "models", ROOT, "empty")  # onto an empty folder
    assert names_of(host) == ["README.md", "empty"]
    moved = host.lookup(ROOT, "empty")
    assert sorted(names_of(host, moved)) == ["a.bin", "deep", "made"]
    assert read_all(host, "empty/deep/b.txt") == b"bee"
    assert host.getattr(host.lookup(moved, "a.bin")).mode & 0o111
    host.rename(moved, "a.bin", ROOT, "a.bin")
    assert host.getattr(host.lookup(ROOT, "a.bin")).mode & 0o111
    again = make()  # the journal holds the same folder
    assert sorted(names_of(again)) == ["README.md", "a.bin", "empty"]


def test_opening_with_truncation_and_the_sources_of_a_commit(env):  # noqa: F811
    make, _, _ = env
    host = make()
    ino = host.lookup(ROOT, "README.md")
    handle = host.open(ino, W | TRUNC)
    assert host.read(handle, 0, 10) == b""
    host.fsync(handle)
    host.release(handle)
    host.rename(host.lookup(ROOT, "models"), "a.bin", ROOT, "kept.bin")
    host.unlink(host.lookup(host.lookup(ROOT, "models"), "deep"), "b.txt")
    sources = host.commit_sources()
    assert sources["models/deep/b.txt"] is None and sources["models/a.bin"] is None and sources["kept.bin"] is not None
    assert host.diff() == {"added": ["kept.bin"], "modified": ["README.md"],
                           "removed": ["models/a.bin", "models/deep/b.txt"]}
    host.save_point("one")
    assert host.prune_points(now=host.last_point + 10**8) >= 0
