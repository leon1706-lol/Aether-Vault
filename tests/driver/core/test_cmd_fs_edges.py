"""What `av fs` refuses and prints for the answers a plain mount rarely gives."""
from __future__ import annotations

import pytest

from click.testing import CliRunner

from av_sdk import storage
from av_sdk import driver_repo
from av_areas.system.command import fs as cmd_fs
from av_cli.main import cli
from av_driver import api


def run(*args, code=0):
    result = CliRunner().invoke(cli, list(args))
    assert result.exit_code == code, (result.output, result.exception)
    return result.output


def test_options_that_do_not_go_together_are_named(tmp_path):
    where = str(tmp_path / "m")
    for extra, says in ((["--all-versions", "--mode", "overlay"], "all-versions"),
                        (["--adapter", "projfs", "--mode", "overlay"], "read-only"),
                        (["--adapter", "kernel", "--mode", "writeback"], "kernel path"),
                        (["--mode", "writeback", "--guarantee", "offline"], "offline")):
        assert says in run("fs", "mount", where, "--repo", str(tmp_path), *extra, code=15)
    assert "--allow-private" in run("fs", "mount", where, "--repo", str(tmp_path), "--allow-private", code=15)
    assert "--profile-name needs" in run("fs", "mount", where, "--repo", str(tmp_path), "--profile-name", "p", code=15)


def test_a_mount_says_what_it_could_not_do(monkeypatch, tmp_path):
    monkeypatch.setattr(api, "mount", lambda path, root, **options: {"note": "source data, not versioned", "missing": 2,
                                                                     "missing_files": ["a", "b"], "audited": True})
    out = run("fs", "mount", str(tmp_path / "m"), "--repo", str(tmp_path))
    assert "no commit behind it" in out and "2 file(s)" in out and "  a" in out and "company records" in out


def test_a_profile_from_the_registry_sets_the_mount(monkeypatch, tmp_path):
    seen: dict = {}
    monkeypatch.setattr(driver_repo, "remote_spec", lambda repo, given: {"url": "u"})
    monkeypatch.setattr(driver_repo, "with_profile", lambda name, resolved, wanted, mode_given: {
        "ref": "v2", "mode": "overlay", "cache_limit": "1G", "bandwidth": None})
    monkeypatch.setattr(api, "mount", lambda path, root, **options: seen.update(options) or {})
    run("fs", "mount", str(tmp_path / "m"), "--repo", "remote://p", "--profile-name", "train")
    assert (seen["ref"], seen["mode"], seen["cache_limit"]) == ("v2", "overlay", "1G")


def test_a_profile_that_cannot_be_read_stops_the_mount(monkeypatch, tmp_path):
    def refused(repo, given):
        raise storage.StorageError("validation", "no such profile here", "no_profile")

    monkeypatch.setattr(driver_repo, "remote_spec", refused)
    monkeypatch.setattr(api, "mount", lambda *a, **k: pytest.fail("mounted although the profile was refused"))
    assert "no such profile here" in run("fs", "mount", str(tmp_path / "m"), "--repo", "remote://p", "--profile-name", "x", code=15)


def test_unmount_sync_refresh_and_adopt_report(monkeypatch):
    monkeypatch.setattr(api, "unmount", lambda target, discard: {"path": "/m", "not_sent": {"unsent_commits": 1, "local": ["f"]}})
    assert "NOT sent yet: 1 commit(s) and 1 changed file(s)" in run("fs", "unmount", "m")
    states = iter([{"branch": "main", "local": ["f"], "unsent_commits": 0, "online": False, "conflicts": [{"message": "both"}],
                    "last_error": "boom"},
                   {"local": [], "unsent_commits": 0, "uploaded": 3, "online": True, "conflicts": [], "last_error": None}])
    monkeypatch.setattr(api, "sync", lambda target: next(states))
    monkeypatch.setattr(cmd_fs.time, "sleep", lambda seconds: None)
    assert "write-back to the source: 0 file(s)" in run("fs", "sync", "m", "--wait")
    monkeypatch.setattr(api, "sync", lambda target: {"branch": "main", "local": ["f"], "unsent_commits": 2, "online": False,
                                                     "conflicts": [{"message": "both"}], "last_error": "boom"})
    out = run("fs", "sync", "m")
    assert "2 commit(s) not sent (offline)" in out and "conflict: both" in out and "last problem: boom" in out
    monkeypatch.setattr(api, "refresh", lambda target: {"path": "/m", "commit": "c" * 64, "previous_commit": "c" * 64, "ref": "main"})
    assert "(unchanged)" in run("fs", "refresh", "m")
    monkeypatch.setattr(api, "adopt", lambda *a: {"files": 4, "commit": "d" * 64, "branch": "adopt/x"})
    assert "Committed 4 file(s)" in run("fs", "adopt", "m", "--into", ".", "-m", "msg")


def test_provenance_of_a_changed_file_with_many_pieces(monkeypatch):
    pieces = [{"name": "", "digest": f"{n:064x}", "size": 1, "state": "verified", "verified_at": "now"} for n in range(60)]
    monkeypatch.setattr(api, "provenance", lambda file: {"file": file, "commit": "c" * 64, "changed": True, "pieces": pieces})
    out = run("fs", "provenance", "f")
    assert "Changed in this folder" in out and "and 10 more pieces" in out
    assert run("fs", "diff", "--help")


def test_checkpoint_lines():
    assert cmd_fs._checkpoint_lines(None) == "" and cmd_fs._writeback_lines(None) == ""
    lines = cmd_fs._checkpoint_lines({"branch": "ck", "commits": [1], "waiting": [], "last_error": "full"})
    assert "checkpoints go to ck: 1 committed" in lines and "full" in lines
