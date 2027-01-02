"""`av config/add/rm/unstage/file/status` output paths and fsutil retry/lock helpers."""
import json
import os
import threading

import pytest
from click.testing import CliRunner

from python.av_engine import fsutil
from python.av_engine import client as client_mod
from python.av_cli.main import cli


def av(*args):
    return CliRunner().invoke(cli, list(args))


def data(result):
    assert result.exit_code == 0, result.output
    return json.loads(result.output)["data"]


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setattr(client_mod.VaultClient, "server_available", lambda self: False)
    assert av("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    return tmp_path


def commit(repo, files, message="m"):
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
        assert av("add", name).exit_code == 0
    assert av("commit", "-m", message, "--no-upload").exit_code == 0


def test_config_show_and_set(repo):
    shown = data(av("--output", "json", "config"))
    assert set(shown) >= {"lfs_threshold_mb", "remote_url", "project_name", "project_id"}
    assert "LFS threshold" in av("config").output
    out = av("config", "7", "--remote-url", "http://r:1", "--name", "proj").output
    assert "Configured remote URL to http://r:1" in out and "project name to proj" in out and "LFS threshold to 7 MB" in out
    changed = data(av("--output", "json", "config", "--remote-url", "http://s:2"))["changed"]
    assert changed == {"remote_url": "http://s:2"}


def test_add_json_and_rm_variants(repo):
    (repo / "a.txt").write_text("1")
    staged = data(av("--output", "json", "add", "a.txt"))
    assert staged["count"] == 1 and len(staged["staged"]) == 1
    av("commit", "-m", "m", "--no-upload")
    commit(repo, {"d/b.txt": "b", "d/c.txt": "c"})
    assert av("rm", "nothing.txt").exit_code == 15
    outside = av("rm", str(repo.parent / "elsewhere.txt"))
    assert outside.exit_code == 15
    cached = data(av("--output", "json", "rm", "--cached", "d/b.txt"))
    assert cached == {"removed": ["d/b.txt"], "count": 1, "cached": True} and (repo / "d" / "b.txt").exists()
    removed = data(av("--output", "json", "rm", "d"))
    assert removed["removed"] == ["d/c.txt"] and not (repo / "d" / "c.txt").exists()
    assert "Removed 1 file(s) from tracking" in av("rm", "a.txt").output
    status = av("status").output
    assert "Changes to be committed:" in status and "removed:  a.txt" in status
    assert data(av("--output", "json", "status"))["removed"] == ["a.txt", "d/b.txt", "d/c.txt"]


def test_status_text_sections(repo):
    commit(repo, {"a.txt": "1", "b.txt": "2"})
    (repo / "a.txt").write_text("changed again!")
    os.remove(repo / "b.txt")
    (repo / "u.txt").write_text("u")
    (repo / "s.txt").write_text("s")
    av("add", "s.txt")
    text = av("status").output
    assert "staged:   s.txt" in text and "Changes not staged for commit:" in text and "modified: a.txt" in text
    assert "Deleted files:" in text and "deleted:  b.txt" in text and "Untracked files:" in text and "u.txt" in text


def test_unstage_paths(repo):
    assert "Nothing staged to unstage" in av("unstage").output
    assert data(av("--output", "json", "unstage"))["reason"] == "nothing_staged"
    commit(repo, {"a.txt": "1"})
    (repo / "a.txt").write_text("2")
    (repo / "b.txt").write_text("b")
    av("add", "a.txt", "b.txt")
    none = av("unstage", "ghost.txt")
    assert "None of the given paths are staged" in none.output
    assert data(av("--output", "json", "unstage", "ghost.txt"))["reason"] == "none_matched"
    assert data(av("--output", "json", "unstage", "b.txt"))["unstaged"] == ["b.txt"]
    assert av("unstage").exit_code == 0
    assert "Nothing staged" in av("unstage").output


def test_file_scaffolds(repo):
    assert "Nothing to do" in av("file").output
    assert data(av("--output", "json", "file"))["generated"] == {}
    assert "Wrote" in av("file", "--avignore", "--avattributes").output
    again = data(av("--output", "json", "file", "--avignore", "--avattributes"))["generated"]
    assert again == {"avignore": "already_exists", "avattributes": "already_exists"}
    assert "already exists" in av("file", "--avignore").output and "already exists" in av("file", "--avattributes").output
    (repo / ".avignore").unlink()
    assert data(av("--output", "json", "file", "--avignore"))["generated"] == {"avignore": "written"}


# ---- fsutil ---------------------------------------------------------------------

def test_replace_and_read_retry_on_permission_errors(tmp_path, monkeypatch):
    target = tmp_path / "t.txt"
    target.write_text("old")
    source = tmp_path / "s.txt"
    source.write_text("new")
    real = os.replace
    attempts = []

    def flaky(a, b):
        attempts.append(1)
        if len(attempts) < 3:
            raise PermissionError("busy")
        return real(a, b)

    monkeypatch.setattr(fsutil.os, "replace", flaky)
    monkeypatch.setattr(fsutil.time, "sleep", lambda s: None)
    fsutil._replace_with_retry(source, target)
    assert target.read_text() == "new" and len(attempts) == 3
    monkeypatch.setattr(fsutil.os, "replace", lambda a, b: (_ for _ in ()).throw(PermissionError("locked")))
    with pytest.raises(PermissionError):
        fsutil._replace_with_retry(source, target, attempts=2)
    reads = []
    real_read = type(target).read_text

    def flaky_read(self, *a, **k):
        reads.append(1)
        if len(reads) < 2:
            raise PermissionError("busy")
        return real_read(self, *a, **k)

    monkeypatch.setattr(type(target), "read_text", flaky_read)
    assert fsutil.read_text_with_retry(target) == "new"
    monkeypatch.setattr(type(target), "read_text", lambda self, *a, **k: (_ for _ in ()).throw(PermissionError("x")))
    with pytest.raises(PermissionError):
        fsutil.read_text_with_retry(target, attempts=2)


def test_version_and_long_path_fallbacks(monkeypatch):
    import builtins

    real = builtins.__import__

    def deny(name, globals=None, locals=None, fromlist=(), level=0):
        if (name == "importlib.metadata") or (name == "av_core._version"):
            raise ImportError(name)
        return real(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", deny)
    assert fsutil.get_version() == "dev"
    monkeypatch.setattr(builtins, "__import__", real)


@pytest.mark.skipif(os.name == "nt", reason="pathlib cannot build a PosixPath on Windows")
def test_long_path_is_unchanged_off_windows():
    assert str(fsutil.long_path("rel/path")) == str(fsutil.Path("rel/path"))


@pytest.mark.skipif(os.name != "nt", reason="extended-length prefixes are a Windows path form")
def test_long_path_unc_and_prefixed_forms():
    unc = fsutil.long_path("\\\\server\\share\\x")
    prefixed = fsutil.long_path(fsutil._EXT + "C:\\already")
    assert str(unc).startswith(fsutil._EXT + "UNC") and str(prefixed) == fsutil._EXT + "C:\\already"


def test_repo_lock_timeout_and_reentrancy(tmp_path, monkeypatch):
    monkeypatch.setenv("AV_LOCK_TIMEOUT", "bogus")
    (tmp_path / ".av").mkdir()
    outer = fsutil.RepoLock(tmp_path).acquire()
    inner = fsutil.RepoLock(tmp_path).acquire()
    inner.release()
    outer.release()
    monkeypatch.setenv("AV_LOCK_TIMEOUT", "0.1")
    holder = fsutil.RepoLock(tmp_path).acquire()
    errors = []

    def contend():
        try:
            fsutil.RepoLock(tmp_path).acquire()
        except fsutil.RepoLockedError as exc:
            errors.append(str(exc))

    worker = threading.Thread(target=contend)
    worker.start()
    worker.join(5)
    holder.release()
    assert errors and "locked by another writer" in errors[0]
    monkeypatch.setattr(fsutil, "_try_os_lock", lambda handle: False)
    with pytest.raises(fsutil.RepoLockedError, match="gave up after 0.1 s"):
        fsutil.RepoLock(tmp_path, name="other").acquire()


def test_os_lock_helpers_swallow_oserror(tmp_path):
    first = open(tmp_path / "l", "a+b")
    second = open(tmp_path / "l", "a+b")
    try:
        assert fsutil._try_os_lock(first) is True
        assert fsutil._try_os_lock(second) is False
        fsutil._os_unlock(first)
        assert fsutil._try_os_lock(second) is True
        fsutil._os_unlock(second)
        second.close()
        with pytest.raises(ValueError):
            fsutil._os_unlock(second)
    finally:
        first.close()
        second.close()
