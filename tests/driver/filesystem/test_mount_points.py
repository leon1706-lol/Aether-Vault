"""A mount point that is not there yet is created, and removed again when the mount fails; a free drive letter is accepted."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from av_driver.errors import DriverError
from av_driver.fs import mountpoint
from av_driver.fs.manager import MountManager
from tests.driver.filesystem.test_manager import FakeAdapter, home, repo, spec  # noqa: F401  (fixtures)


def missing(home, repo, name):  # noqa: F811
    wanted = spec(home, repo, name)
    Path(wanted["path"]).rmdir()
    return wanted


def test_the_folder_is_created_for_the_mount(home, repo):  # noqa: F811
    manager = MountManager(adapter=FakeAdapter())
    wanted = missing(home, repo, "new")
    manager.mount(wanted)
    assert Path(wanted["path"]).is_dir()
    manager.unmount("new")


def test_a_created_folder_is_removed_when_the_mount_fails(home, repo):  # noqa: F811
    manager = MountManager(adapter=FakeAdapter(fail=OSError("refused")))
    wanted = missing(home, repo, "gone")
    with pytest.raises(DriverError, match="refused"):
        manager.mount(wanted)
    assert not Path(wanted["path"]).exists()


def test_a_folder_that_cannot_be_created_is_reported(home, repo, monkeypatch):  # noqa: F811
    def refuse(path):
        raise OSError("read-only disk")

    monkeypatch.setattr(mountpoint, "prepare", refuse)
    with pytest.raises(DriverError, match="cannot create"):
        MountManager(adapter=FakeAdapter()).mount(missing(home, repo, "no"))


@pytest.mark.skipif(sys.platform != "win32", reason="drive letters are a Windows matter")
def test_a_free_drive_letter_is_a_mount_point():
    free = next(f"{letter}:\\" for letter in "ZYXWVUTSRQ" if not Path(f"{letter}:\\").exists())
    assert mountpoint.problem(free[:2] + "\\") is None
    assert mountpoint.prepare(free) is False
    assert mountpoint.problem(Path.home().anchor) is not None
