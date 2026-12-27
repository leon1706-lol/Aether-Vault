"""Threat: a link redirects a mount somewhere else."""
from __future__ import annotations

import os
import subprocess
import sys

from av_driver.fs import mountpoint


def linked(link, target) -> None:
    if sys.platform == "win32":  # a junction needs no special right, a symbolic link does
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    else:
        os.symlink(target, link, target_is_directory=True)


def test_a_mount_point_that_is_or_goes_through_a_link_is_refused(tmp_path):
    real = tmp_path / "real"
    (real / "inner").mkdir(parents=True)
    linked(tmp_path / "link", real)
    for point in (tmp_path / "link", tmp_path / "link" / "inner", tmp_path / "link" / "new"):
        assert "is a link" in str(mountpoint.problem(point)), point
    assert mountpoint.problem(real / "inner") is None


def test_a_mount_point_in_the_repository_or_its_store_is_refused(tmp_path):
    repo = tmp_path / "repo"
    (repo / ".av" / "objects").mkdir(parents=True)
    assert ".av" in str(mountpoint.problem(repo / ".av" / "objects"))
    assert "working tree" in str(mountpoint.problem(repo / "sub", repo))
    assert "NUL" in str(mountpoint.problem("a\0b"))
