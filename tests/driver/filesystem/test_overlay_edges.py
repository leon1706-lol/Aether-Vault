"""An editable folder: unknown entries, open handles at discard and restore, files that cannot be cleared away."""
from __future__ import annotations

from pathlib import Path

import pytest

from av_driver.errors import DriverError
from av_driver.fs.tree import ROOT
from tests.driver.filesystem.test_overlay import TRUNC, W, env, names_of, read_all  # noqa: F401  (fixture)


def refused(says, call, *args):
    with pytest.raises(DriverError, match=says):
        call(*args)


def test_unknown_entries_and_executable_files(env):  # noqa: F811
    make, _, _ = env
    host = make()
    refused("no such entry", host.getattr, 999)
    readme = host.lookup(ROOT, "README.md")
    refused("not a folder", host.create, readme, "x")
    handle = host.create(ROOT, "tool", 0o755)
    assert host.getattr(host.lookup(ROOT, "tool")).mode & 0o111
    host.release(handle)


def test_idle_is_reported_and_stray_files_that_stay_are_left(env, monkeypatch):  # noqa: F811
    make, _, _ = env
    host = make()
    idle = []
    host._on_idle = lambda: idle.append(1)
    handle = host.create(ROOT, "new")
    host.write(handle, 0, b"abc")
    assert host.read(handle, 0, 9) == b"abc" and idle
    (host.files_dir / "99999").write_bytes(b"left over")

    def held(self, missing_ok=False):
        raise OSError("in use")

    monkeypatch.setattr(Path, "unlink", held)
    host.release(handle)
    assert (host.files_dir / "99999").exists()
    monkeypatch.undo()
    host.discard()
    assert "new" not in names_of(host)


def test_a_restore_point_belongs_to_its_version_and_needs_closed_files(env):  # noqa: F811
    make, snap, _ = env
    host = make()
    handle = host.create(ROOT, "new")
    host.write(handle, 0, b"abc")
    host.release(handle)
    host.save_point("one")
    number = host.points()[0]["id"]
    open_one = host.open(host.lookup(ROOT, "new"))
    refused("files are open", host.restore_point, number, snap)
    host.release(open_one)
    from dataclasses import replace

    refused("another version", host.restore_point, number, replace(snap, commit="d" * 64))
