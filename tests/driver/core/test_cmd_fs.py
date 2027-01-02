"""`av fs mount`: option combinations, mount points, and the first two failures a user can hit (28, 29)."""
from __future__ import annotations

import itertools
import json
import os
import subprocess
import sys

import pytest

from av_areas.system.command import fs as cmd_fs
from av_driver import api
from av_driver.fs import mountpoint
from tests.driver.core.test_cmd_driver import run as run_driver
from _engine_patch import patch_engine  # noqa: E402
from av_cli import driver_frame


def fs(*args, json_mode=True):
    from click.testing import CliRunner

    from av_cli.main import cli

    return CliRunner().invoke(cli, (["--output", "json"] if json_mode else []) + ["fs", *args])


def error(result):
    return json.loads(result.output)["error"]


# ---- the option table -------------------------------------------------------------------------------------------

SOURCE_KINDS = {"ref": "main", "all_versions": True, "diff": "a..b", "checkpoints": "branch", "source": "s3://b/p"}


@pytest.mark.parametrize("a,b", list(itertools.combinations(SOURCE_KINDS, 2)))
def test_two_source_options_are_never_accepted_together(a, b):
    assert cmd_fs.conflicts({a: SOURCE_KINDS[a], b: SOURCE_KINDS[b]}) is not None, (a, b)
    assert cmd_fs.conflicts({a: SOURCE_KINDS[a]}) is None


@pytest.mark.parametrize("opts,needle", [
    ({"mode": "overlay", "all_versions": True}, "--mode overlay"),
    ({"mode": "writeback", "diff": "a..b"}, "--mode writeback"),
    ({"mode": "overlay", "adapter": "projfs"}, "projfs"),
    ({"mode": "writeback", "adapter": "projfs"}, "projfs"),
    ({"mode": "writeback", "guarantee": "offline"}, "offline"),
    ({"guarantee": "strict", "allow_unverified_commit": True}, "allow-unverified-commit"),
    ({"guarantee": "complete", "allow_unverified_commit": True}, "allow-unverified-commit"),
    ({"layout": "huggingface", "diff": "a..b"}, "--layout"),
    ({"layout": "ollama", "all_versions": True}, "--layout"),
    ({"layout": "ollama", "source": "s3://b"}, "ollama"),
    ({"source": "s3://b", "guarantee": "strict"}, "strict"),
])
def test_the_remaining_combinations_are_refused_with_a_sentence(opts, needle):
    assert needle in cmd_fs.conflicts(opts)


@pytest.mark.parametrize("opts", [{"mode": "read-only", "all_versions": True}, {"mode": "overlay", "ref": "main"}, {"layout": "ollama", "ref": "x"},
                                  {"guarantee": "offline", "mode": "overlay"}, {"adapter": "dokany", "mode": "overlay"}, {}])
def test_sensible_combinations_pass(opts):
    assert cmd_fs.conflicts(opts) is None


def test_the_command_line_reports_a_clash_and_a_bad_label_as_validation(tmp_path):
    out = fs("mount", str(tmp_path / "m"), "--repo", ".", "--ref", "main", "--diff", "a..b")
    assert out.exit_code == 15 and "cannot be combined" in error(out)["message"]
    out = fs("mount", str(tmp_path / "m"), "--repo", ".", "--label", "bad label")
    assert out.exit_code == 15 and "KEY=VALUE" in error(out)["message"]
    out = fs("mount", str(tmp_path / "m"))
    assert out.exit_code == 15 and "--repo is required" in error(out)["message"]
    out = fs("--help", json_mode=False)
    assert "mount" in out.output


# ---- the two new failures ---------------------------------------------------------------------------------------

def test_without_the_package_mount_exits_28_with_the_install_command(tmp_path, monkeypatch):
    monkeypatch.setattr(driver_frame, "driver_installed", lambda: False)
    out = fs("mount", str(tmp_path / "m"), "--repo", "remote://x")
    assert out.exit_code == 28 and error(out)["code"] == "driver_required" and "pip install" in error(out)["message"]


def test_a_bad_mount_point_exits_29(tmp_path):
    run_driver("enable", "fs")
    (tmp_path / "full").mkdir()
    (tmp_path / "full" / "x").write_text("1")
    out = fs("mount", str(tmp_path / "full"), "--repo", "remote://x")
    assert out.exit_code == 29 and error(out)["code"] == "mount_failed" and "not empty" in error(out)["message"]


def test_the_checks_come_in_the_order_a_user_can_fix_them(tmp_path, monkeypatch):
    target = tmp_path / "m"
    target.mkdir()
    assert fs("mount", str(target), "--repo", "remote://x").exit_code == 28 and "fs module is not enabled" in error(fs("mount", str(target), "--repo", "remote://x"))["message"]
    run_driver("enable", "fs")
    run_driver("off")
    off = error(fs("mount", str(target), "--repo", "remote://x"))["message"]
    assert "switched off" in off and "av driver on" in off
    run_driver("on")
    monkeypatch.setattr(api, "filesystem_drivers", lambda: {"fuse3": False})
    assert "no filesystem driver" in error(fs("mount", str(target), "--repo", "remote://x"))["message"]
    monkeypatch.setattr(api, "filesystem_drivers", lambda: {"fuse3": True})
    def no_runtime():
        raise api.DriverError("mount_failed", "the runtime could not start")

    monkeypatch.setattr(api.runtime_mod, "ensure_runtime", no_runtime)
    monkeypatch.setattr(api, "_repo_spec", lambda repo, resolved: {"kind": "local", "root": str(tmp_path)})
    monkeypatch.setattr("av_sdk.driver_repo.remote_spec", lambda spec, root=None: None)
    out = fs("mount", str(target), "--repo", "remote://x")
    assert out.exit_code == 29 and error(out)["code"] == "mount_failed"


def test_a_local_repository_cannot_be_mounted_inside_itself(tmp_path):
    run_driver("enable", "fs")
    out = fs("mount", str(tmp_path / "repo" / "m"), "--repo", str(tmp_path / "repo"))
    assert out.exit_code == 29 and "working tree" in error(out)["message"]


# ---- mount points ------------------------------------------------------------------------------------------------

def test_mount_point_rules(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert mountpoint.problem(empty) is None
    assert mountpoint.problem(tmp_path / "new") is None  # the parent exists, the folder is created for the mount
    assert mountpoint.prepare(tmp_path / "new") is True and mountpoint.prepare(tmp_path / "new") is False
    assert "does not exist" in mountpoint.problem(tmp_path / "no" / "such")
    (tmp_path / "file").write_text("x")
    assert "not a folder" in mountpoint.problem(tmp_path / "file")
    (empty / "x").write_text("x")
    assert "not empty" in mountpoint.problem(empty)
    assert ".av" in mountpoint.problem(tmp_path / "r" / ".av" / "m")
    assert "working tree" in mountpoint.problem(tmp_path / "r" / "m", tmp_path / "r")
    assert mountpoint.problem(tmp_path / "m", tmp_path / "r") is None


def test_a_link_is_refused_as_a_mount_point_and_as_a_parent(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    if sys.platform == "win32":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(real)], check=True, capture_output=True)
    else:
        os.symlink(real, link)
    assert "is a link" in mountpoint.problem(link)
    assert "is a link" in mountpoint.problem(link / "inside")
    assert mountpoint._is_link(tmp_path / "missing") is False


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX ownership")
def test_a_folder_of_another_user_is_refused(tmp_path, monkeypatch):
    folder = tmp_path / "f"
    folder.mkdir()
    monkeypatch.setattr(mountpoint.os, "getuid", lambda: os.stat(folder).st_uid + 1)
    assert "another user" in mountpoint.problem(folder)


def test_a_registry_repository_needs_a_repository_to_find_the_remote(tmp_path, monkeypatch):
    from av_sdk import driver_repo
    from av_sdk.storage import StorageError

    patch_engine(monkeypatch, "find_repo_root", lambda: None)
    with pytest.raises(StorageError) as caught:
        driver_repo.remote_spec("remote://x")
    assert "inside one" in str(caught.value)
    assert driver_repo.remote_spec("./plain") is None
    with pytest.raises(StorageError):
        driver_repo.remote_spec("remote://origin/", tmp_path)
