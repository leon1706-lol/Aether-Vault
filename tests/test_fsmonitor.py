"""The filesystem monitor may only ever narrow work: its answer must equal a full scan's (`AV_FSMONITOR`)."""
import os
import random
import shutil
from types import SimpleNamespace

import pytest

from python.av_engine import fswatch
from python.av_cli import core
from python.av_cli.core import Index, _status_full, compute_status, visible_working_file

pytest.importorskip("watchdog")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_FSMONITOR", "1")
    monkeypatch.setenv("AV_DAEMON_SERVING", "1")
    core.init_repo_structure(tmp_path) if hasattr(core, "init_repo_structure") else None
    (tmp_path / ".av").mkdir(exist_ok=True)
    (tmp_path / ".gitignore").write_text("*.log\nbuild/\n")
    yield tmp_path
    fswatch.reset()


def norm(result):
    return tuple(sorted(part) for part in result)


def index_for(root):
    idx = Index(root)
    for path in sorted(core.iter_working_files(root, repo_root=root)):
        st = path.stat()
        idx.entries[path.relative_to(root).as_posix()] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "hash": "h"}
    return idx


def both(root, idx):
    return norm(compute_status(root, idx)), norm(_status_full(root, idx, False))


def test_the_visibility_predicate_matches_the_walk(repo):
    for name in ("a.txt", "b.log", "build/c.txt", "d/e.pyc", "d/f.txt", "__pycache__/g.txt", "d/x.av-pointer"):
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x")
    walked = {p.relative_to(repo).as_posix() for p in core.iter_working_files(repo, repo_root=repo)}
    visible = visible_working_file(repo)
    every = {p.relative_to(repo).as_posix() for p in repo.rglob("*") if p.is_file() and ".av" not in p.parts}
    assert {rel for rel in every if visible(rel)} == walked
    assert visible("build", True) is False and visible("d", True) is True


def test_narrowed_status_equals_full_status_across_random_operations(repo):
    rng = random.Random(7)
    idx = index_for(repo)
    assert both(repo, idx)[0] == both(repo, idx)[1]  # first call builds the baseline
    names = [f"{d}/f{i}.txt".lstrip("/") for d in ("", "a", "a/b", "c") for i in range(4)] + ["x.log", "build/y.txt"]
    for step in range(60):
        op = rng.choice(["create", "modify", "delete", "rename", "rmdir", "stage", "reindex"])
        rel = rng.choice(names)
        path = repo / rel
        if op == "create":
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"v{step}")
        elif op == "modify" and path.exists():
            path.write_text(f"changed{step}")
        elif op == "delete" and path.exists():
            path.unlink()
        elif op == "rename" and path.exists():
            dest = repo / rng.choice(names)
            dest.parent.mkdir(parents=True, exist_ok=True)
            if not dest.is_dir():
                os.replace(path, dest)
        elif op == "rmdir" and (repo / "a").exists():
            shutil.rmtree(repo / "a")
        elif op == "stage" and idx.entries:
            idx.entries[rng.choice(sorted(idx.entries))]["staged"] = True
        elif op == "reindex":
            idx = index_for(repo)
        narrowed, full = both(repo, idx)
        assert narrowed == full, f"step {step} {op} {rel}"


def test_it_falls_back_to_the_full_scan_when_the_watcher_cannot_be_trusted(repo, monkeypatch):
    idx = index_for(repo)
    compute_status(repo, idx)
    mon = fswatch.monitor_for(repo)
    (repo / "new.txt").write_text("1")
    mon.valid = False
    assert "new.txt" in compute_status(repo, idx)[3]
    mon.valid = True
    monkeypatch.setattr(fswatch, "COOKIE_TIMEOUT", 0.0)
    # events stop arriving: the cookie is never seen, however late one that was already on its way comes in
    monkeypatch.setattr(mon, "_cookie_seen", SimpleNamespace(clear=lambda: None, set=lambda: None, wait=lambda _: False))
    (repo / "later.txt").write_text("2")
    assert "later.txt" in compute_status(repo, idx)[3] and mon.valid is False


def test_a_late_event_of_the_last_cookie_does_not_end_the_next_wait(repo, monkeypatch):
    compute_status(repo, index_for(repo))
    mon = fswatch.monitor_for(repo)
    assert mon.sync()
    last = repo / ".av" / mon._cookie_name
    real = fswatch.Path.write_bytes

    def only_the_old_one_arrives(path, data):
        if path.name.startswith(fswatch.COOKIE):
            monkeypatch.setattr(mon, "record", lambda *a: None)
            type(mon).record(mon, str(last))
            return len(data)
        return real(path, data)

    monkeypatch.setattr(fswatch.Path, "write_bytes", only_the_old_one_arrives)
    monkeypatch.setattr(fswatch, "COOKIE_TIMEOUT", 0.05)
    assert mon.sync() is False


def test_without_the_env_flags_nothing_is_started(repo, monkeypatch):
    monkeypatch.delenv("AV_FSMONITOR")
    compute_status(repo, index_for(repo))
    assert fswatch._monitors == {} and fswatch.enabled() is False


def test_start_reports_a_missing_or_failing_watchdog(repo, monkeypatch):
    mon = fswatch.Monitor(repo)
    import watchdog.observers as observers

    class Broken:
        def schedule(self, *a, **k):
            raise OSError("no inotify")

    monkeypatch.setattr(observers, "Observer", Broken)
    assert mon.start() is False and mon.valid is False
    monkeypatch.setitem(__import__("sys").modules, "watchdog.observers", None)
    assert fswatch.Monitor(repo).start() is False


def test_record_ignores_paths_outside_the_repo_and_the_av_directory(repo):
    mon = fswatch.Monitor(repo)
    mon.record("", str(repo.parent / "elsewhere"), str(repo), str(repo / ".av" / "index"), str(repo / "ok.txt"))
    assert mon.drain() == {"ok.txt"} and mon.drain() == set()


def test_sync_is_false_before_start_and_when_the_cookie_cannot_be_written(repo):
    mon = fswatch.Monitor(repo)
    assert mon.sync() is False
    mon.valid = True
    shutil.rmtree(repo / ".av")
    assert mon.sync() is False and mon.valid is False


def test_stop_is_safe_twice(repo):
    mon = fswatch.monitor_for(repo)
    mon.stop()
    mon.stop()


def test_the_predicate_honours_avignore_and_gitignore_on_every_directory_level(repo):
    (repo / ".avignore").write_text("scratch\n")
    (repo / ".gitignore").write_text("cache/\n")
    visible = visible_working_file(repo)
    assert visible("scratch/deep/a.txt") is False and visible("top/scratch", True) is False
    assert visible("cache/x/a.txt") is False and visible("keep/a.txt") is True


def test_dir_mtimes_skip_a_directory_that_vanishes_during_the_walk(repo, monkeypatch):
    (repo / "gone").mkdir()
    (repo / "kept").mkdir()
    real = fswatch.Path.stat

    def flaky(self, *a, **k):
        if self.name == "gone":
            raise OSError("vanished")
        return real(self, *a, **k)

    monkeypatch.setattr(fswatch.Path, "stat", flaky)
    found = fswatch._dir_mtimes(repo, lambda rel, is_dir=False: True)
    assert "gone" not in found and "kept" in found and "" in found
