"""python/av_engine/statcache.py: what the native launcher is allowed to reprint."""
import json
import os
import shutil

import pytest
from click.testing import CliRunner

from python.av_engine import fswatch
from python.av_engine import statcache
from python.av_engine import observe
from python.av_cli.main import cli


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "a.py").write_text("x", encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "skipped.js").write_text("x", encoding="utf-8")
    assert CliRunner().invoke(cli, ["add", "."]).exit_code == 0
    return tmp_path


def test_only_two_exact_calls_are_cached():
    assert statcache.command_key(["status"]) == "status"
    assert statcache.command_key(["--output", "json", "--verbose", "status"]) == "status"
    assert statcache.command_key(["--output=json", "add", "."]) == "add"
    for argv in (["add", "data"], ["add", ".", "--threads", "1"], ["commit"], ["status", "--help"], []):
        assert statcache.command_key(argv) is None


def looked_at(repo, argv=("status",)):
    with statcache.recording(repo) as seen:
        assert CliRunner().invoke(cli, list(argv)).exit_code == 0
    return seen


def test_a_recording_holds_the_walked_folders_and_the_stated_files(repo):
    seen = looked_at(repo)
    assert set(seen.dirs) >= {"", "data"} and "node_modules" not in seen.dirs
    assert "node_modules/" in seen.dirs[""] and seen.dirs["data"] == ["a.py"]
    CliRunner().invoke(cli, ["commit", "-m", "one", "--no-upload"])
    info = os.stat(repo / "data" / "a.py")
    assert looked_at(repo).files == {"data/a.py": [info.st_size, info.st_mtime_ns]}
    assert observe.observer is None


def test_the_change_monitor_and_an_unreadable_control_file_stop_the_recording(repo, monkeypatch):
    monkeypatch.setattr(fswatch, "enabled", lambda: True)
    with statcache.recording(repo) as seen:
        assert seen is None
    monkeypatch.setattr(fswatch, "enabled", lambda: False)
    (repo / ".avignore").mkdir()
    with statcache.recording(repo) as seen:
        assert seen is None


def test_a_tracked_file_in_a_skipped_folder_is_only_cached_when_it_was_stated(repo):
    assert CliRunner().invoke(cli, ["add", "node_modules/skipped.js"]).exit_code == 0
    request = {"argv": ["status"], "cwd": str(repo), "env": {}, "isatty": {}}
    path = statcache.cache_file(str(repo), "status")
    statcache.save(repo, "status", looked_at(repo), request, "out", "", "1.0")
    assert path.exists()  # staged files are stated too, so a later edit is noticed
    CliRunner().invoke(cli, ["commit", "-m", "one", "--no-upload"])
    statcache.save(repo, "status", looked_at(repo), request, "out", "", "1.0")
    assert path.exists()
    shutil.rmtree(repo / "data")
    assert statcache._covered(looked_at(repo), "data/a.py")


def test_a_run_is_recorded_only_when_it_is_safe_to_repeat(repo):
    request = {"argv": ["status"], "cwd": str(repo), "env": {}, "isatty": {}}
    seen = looked_at(repo)

    def save(req=request, stderr=""):
        statcache.save(repo, "status", seen, req, "out", stderr, "1.0")
        return statcache.cache_file(req["cwd"], "status").exists()

    assert not save(stderr="a warning")
    assert not save({**request, "cwd": str(repo / "node_modules")})
    assert not save({**request, "cwd": str(repo.parent)})
    assert not save({**request, "env": {"X": "\udcff"}})
    assert save({**request, "cwd": str(repo / "data")})
    path = statcache.cache_file(str(repo / "data"), "status")
    assert repo not in path.parents  # the user's folder, so a repository cannot ship one
    record = json.loads(path.read_text(encoding="utf-8"))
    assert record["stdout"] == "out" and record["files"][".av/index"] and record["files"][".avignore"] is None
    path.unlink()
    (repo / ".gitignore").write_text("*.log", encoding="utf-8")  # changed while the command ran
    assert not save()
