"""watch: watchdog fallbacks, vanished/duplicate files and Ctrl+C; session_store: permissions, corruption and expiry."""
import json
import os
import sys
import time
import types

import pytest
from click.testing import CliRunner

from python.av_engine import session_store
from python.av_areas.system.service import watch as cmd_watch
from python.av_cli.main import cli
from _engine_patch import patch_engine  # noqa: E402


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    return tmp_path


def test_watchdog_missing_means_no_handle(repo, monkeypatch):
    monkeypatch.setitem(sys.modules, "watchdog", None)
    monkeypatch.setitem(sys.modules, "watchdog.events", None)
    assert cmd_watch._try_start_watchdog(repo, "*") is None


def fake_watchdog(monkeypatch):
    started = {}

    class Handler:
        pass

    class Observer:
        def schedule(self, handler, path, recursive):
            started["handler"] = handler

        def start(self):
            started["started"] = True

        def stop(self):
            started["stopped"] = True

        def join(self, timeout=None):
            started["joined"] = True

    events = types.ModuleType("watchdog.events")
    events.FileSystemEventHandler = Handler
    observers = types.ModuleType("watchdog.observers")
    observers.Observer = Observer
    monkeypatch.setitem(sys.modules, "watchdog", types.ModuleType("watchdog"))
    monkeypatch.setitem(sys.modules, "watchdog.events", events)
    monkeypatch.setitem(sys.modules, "watchdog.observers", observers)
    return started


def test_watchdog_handler_filters_events_by_pattern_and_av_dir(repo, monkeypatch):
    started = fake_watchdog(monkeypatch)
    _observer, drain = cmd_watch._try_start_watchdog(repo, "*.ckpt")
    handler = started["handler"]
    ev = lambda src, dest=None: types.SimpleNamespace(src_path=src, dest_path=dest)  # noqa: E731
    handler.on_any_event(ev(str(repo / "a.ckpt"), str(repo / "b.ckpt")))
    handler.on_any_event(ev(str(repo / "note.txt")))
    handler.on_any_event(ev(str(repo / ".av" / "x.ckpt")))
    handler.on_any_event(ev(""))
    monkeypatch.setattr(cmd_watch.os.path, "relpath", lambda *a: (_ for _ in ()).throw(ValueError("drive")))
    handler.on_any_event(ev("D:\\other.ckpt"))
    assert drain() == {"a.ckpt", "b.ckpt"} and drain() == set()


def run_watch(repo, monkeypatch, sleeper, *args, handle=None, walk=None):
    monkeypatch.setattr(cmd_watch, "_try_start_watchdog", lambda root, pattern: handle)
    monkeypatch.setattr(cmd_watch.time, "sleep", sleeper)
    if walk:
        monkeypatch.setattr(cmd_watch.os, "walk", walk)
    return CliRunner().invoke(cli, [*args, "watch", "--glob", "*.ckpt", "--interval", "0", "--debounce", "0"])


def interrupt(_seconds):
    raise KeyboardInterrupt


def test_polling_skips_vanished_files_and_av_dirs_then_stops_on_ctrl_c(repo, monkeypatch):
    def walk(root):
        yield str(repo / ".av"), [], ["x.ckpt"]
        yield str(repo), [], ["ghost.ckpt"]

    text = run_watch(repo, monkeypatch, interrupt, walk=walk)
    assert "stopped — 0 auto-commit" in text.output
    as_json = run_watch(repo, monkeypatch, interrupt, "--output", "json", walk=walk)
    assert json.loads(as_json.output.strip().splitlines()[-1])["data"]["reason"] == "keyboard_interrupt"


def test_watchdog_loop_handles_vanished_empty_and_duplicate_files(repo, monkeypatch):
    for name in ("empty.ckpt", "dup.ckpt"):
        (repo / name).write_bytes(b"data")
    drains = iter([{"gone.ckpt"}, {"gone.ckpt"}])
    stopped = []
    observer = types.SimpleNamespace(stop=lambda: stopped.append(1), join=lambda timeout=None: None)
    handle = (observer, lambda: next(drains, set()))
    from python.av_engine.index import Index

    patch_engine(monkeypatch, "hash_file_safe", lambda path: "" if path.endswith("empty.ckpt") else "h")
    monkeypatch.setattr(Index, "get_entry", lambda self, rel: {"hash": "h", "staged": False} if rel == "dup.ckpt" else None)
    ticks = []

    def sleeper(_s):
        ticks.append(1)
        if len(ticks) >= 4:
            raise KeyboardInterrupt

    result = run_watch(repo, monkeypatch, sleeper, handle=handle)
    assert result.exit_code == 0 and "watchdog events" in result.output and stopped == [1]
    assert "new content" not in result.output


def test_session_permissions_corruption_and_expiry(tmp_path, monkeypatch):
    path = tmp_path / "cfg" / "session.json"
    monkeypatch.setattr(session_store, "USER_CONFIG_DIR", path.parent)
    monkeypatch.setattr(session_store, "SESSION_PATH", path)
    assert session_store.load_session() is None
    session_store.save_session(token="t", url="u", username="me", expires_at=time.time() + 60)
    assert session_store.load_session()["username"] == "me"
    session_store.save_session(token="t", url="u", expires_at=time.time() - 5)
    assert session_store.load_session() is None
    path.write_text("{broken")
    assert session_store.load_session() is None
    monkeypatch.setattr(session_store.os, "chmod", lambda *a: (_ for _ in ()).throw(OSError("denied")))
    session_store._secure_permissions(path)
    session_store.clear_session()
    session_store.clear_session()
    assert not path.exists() and os is not None
