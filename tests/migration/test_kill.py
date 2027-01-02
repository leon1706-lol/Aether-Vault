"""A run whose process dies at any point is simply run again, and ends with the same commits."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from av_engine.integrity import check
from av_integrations.migration import engine, explain, state

ROOT = Path(__file__).resolve().parents[2]

#: runs a folder import in its own process and leaves it, without any clean-up, at the named function
DIES = """
import os, sys
from av_engine import fsutil
from av_engine import importhistory
from av_integrations.migration import engine
fsutil.USER_CONFIG_DIR = __import__("pathlib").Path(sys.argv[3])
module, name, after = sys.argv[4].split(":")
target = {"history": importhistory, "engine": engine, "refs": engine.refs, "fsutil": fsutil}[module]
real, calls = getattr(target, name), []
def dies(*a, **k):
    calls.append(1)
    if len(calls) > int(after):
        os._exit(77)
    return real(*a, **k)
setattr(target, name, dies)
engine.run(__import__("pathlib").Path(sys.argv[1]), sys.argv[2])
"""


def project(tmp_path: Path, name: str, like: Path | None = None) -> tuple[Path, str]:
    source, into = tmp_path / "source", tmp_path / name
    into.mkdir()
    if not source.is_dir():
        source.mkdir()
        for number in range(12):
            (source / f"f{number}").write_text(f"content {number}\n")
    if like:  # the same repository settings: the project id is part of every commit
        (into / ".av").mkdir()
        for name_ in ("config", "HEAD"):
            shutil.copy(like / ".av" / name_, into / ".av" / name_)
        for folder in ("objects", "commits", "refs/heads", "refs/tags"):
            (into / ".av" / folder).mkdir(parents=True, exist_ok=True)
    made = engine.make_plan(str(source), "folder")
    engine.prepare(into, made)
    return into, made["id"]


@pytest.mark.parametrize("point", [
    "engine:_write_report:0", "history:_flush_imported:0", "history:_write_imported:0", "history:_settle_imported:0",
    "refs:write_ref:0", "engine:_keep_record:0",
])
def test_killed_then_run_again(tmp_path, point, monkeypatch):
    monkeypatch.setenv("AV_AUTHOR", "Ada")
    plain, plain_id = project(tmp_path, "plain")
    engine.run(plain, plain_id)
    expected = state.State(plain, plain_id).done_revisions()
    into, identifier = project(tmp_path, "killed", like=plain)
    environment = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT / "python"),
                                                              str(ROOT / "packaging" / "aether-vault-plugin-sdk")])}
    done = subprocess.run([sys.executable, "-c", DIES, str(into), identifier, str(tmp_path / "user"), point],
                          env=environment, capture_output=True, text=True, check=False)
    assert done.returncode == 77, done.stderr
    assert engine.run(into, identifier)["state"] == "finalised"
    assert state.State(into, identifier).done_revisions() == expected
    assert engine.verify(into, identifier)["problems"] == []


#: one place to die inside every step the journal writes down
INSIDE = {"transfer": "history:_flush_imported:0", "finalise": "engine:_keep_record:0", "rollback": "engine:_remove_commits:0"}


def test_every_journal_step_has_a_kill_test():
    assert set(INSIDE) == set(state.STEPS)


def test_killed_during_rollback_then_rolled_back_again(tmp_path, monkeypatch):
    monkeypatch.setenv("AV_AUTHOR", "Ada")
    into, identifier = project(tmp_path, "back")
    engine.run(into, identifier)
    environment = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT / "python"),
                                                              str(ROOT / "packaging" / "aether-vault-plugin-sdk")])}
    script = DIES.replace("engine.run(__import__", "engine.rollback(__import__")
    done = subprocess.run([sys.executable, "-c", script, str(into), identifier, str(tmp_path / "user"),
                           INSIDE["rollback"]], env=environment, capture_output=True, text=True, check=False)
    assert done.returncode == 77, done.stderr
    assert state.State(into, identifier).open_steps() == [("rollback", "")]
    assert explain.pending(state.State(into, identifier))[0]["what"] == "continue"
    assert engine.rollback(into, identifier)["state"] == "rolled_back"
    assert state.State(into, identifier).open_steps() == []


#: as DIES, but like a power cut: every file of the repository that was never flushed to the disk loses its content
CUT = """
import os, sys
from pathlib import Path
flushed, real_fsync = set(), os.fsync
def fsync(fd):
    flushed.add(os.fstat(fd).st_ino)
    real_fsync(fd)
os.fsync = fsync
repo = Path(sys.argv[1]) / ".av"
before = {p: p.stat().st_mtime_ns for p in repo.rglob("*") if p.is_file()}
real_exit = os._exit
def cut(code):
    for p in repo.rglob("*"):
        # SQLite flushes through the operating system itself, out of sight of this count
        if p.is_file() and ".db" not in p.name and before.get(p) != p.stat().st_mtime_ns \\
                and os.stat(p).st_ino not in flushed:
            os.chmod(p, 0o600)
            open(p, "wb").close()
    real_exit(code)
os._exit = cut
""" + DIES


@pytest.mark.parametrize("point", ["history:_settle_imported:0", "refs:write_ref:0", "engine:_keep_record:0"])
def test_a_power_cut_loses_no_commit(tmp_path, point, monkeypatch):
    monkeypatch.setenv("AV_AUTHOR", "Ada")
    into, identifier = project(tmp_path, "cut")
    environment = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT / "python"),
                                                              str(ROOT / "packaging" / "aether-vault-plugin-sdk")])}
    done = subprocess.run([sys.executable, "-c", CUT, str(into), identifier, str(tmp_path / "user"), point],
                          env=environment, capture_output=True, text=True, check=False)
    assert done.returncode == 77, done.stderr
    assert engine.run(into, identifier)["state"] == "finalised"
    assert engine.verify(into, identifier)["problems"] == [] and check(into)["sound"]
