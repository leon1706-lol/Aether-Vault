"""core.py helpers: native-core loading, thread/buffer settings, config and ignore files, the auth prompt, remotes and git provenance."""
import logging
import json
import os
import subprocess
import sys
import types

import click
import pytest
from click.testing import CliRunner

from python.av_cli import core
from python.av_cli.main import cli
from _engine_patch import patch_engine  # noqa: E402
from python.av_engine import threads  # noqa: E402


def test_native_core_loader_caches_a_failed_import(monkeypatch):
    patch_engine(monkeypatch, "_aether_core", threads._aether_core)  # restored on teardown; the loader assigns it directly
    patch_engine(monkeypatch, "_aether_core_load_attempted", False)
    monkeypatch.setitem(sys.modules, "aether_core", None)
    assert core._get_aether_core() is None and threads._aether_core_load_attempted is True


def test_cpu_count_prefers_process_count_then_affinity_then_cpu_count(monkeypatch):
    monkeypatch.setattr(os, "process_cpu_count", lambda: 0, raising=False)
    monkeypatch.setattr(os, "sched_getaffinity", lambda pid: {0, 1, 2}, raising=False)
    func = core.cpu_count_for_threading
    assert func() == 3
    monkeypatch.setattr(os, "sched_getaffinity", lambda pid: (_ for _ in ()).throw(OSError("no")), raising=False)
    monkeypatch.setattr(os, "cpu_count", lambda: None)
    assert func() == 1


def test_thread_resolution_order(tmp_path, monkeypatch):
    (tmp_path / ".av").mkdir()
    monkeypatch.setenv("AV_THREADS", "abc")
    patch_engine(monkeypatch, "load_config", lambda root: (_ for _ in ()).throw(RuntimeError("bad cfg")))
    from python.av_engine import perfprofile

    monkeypatch.setattr(perfprofile, "profile_value", lambda key, default: 4)
    assert core.resolve_threads(tmp_path) == 4
    patch_engine(monkeypatch, "load_config", lambda root: {"threads": 6})
    assert core.resolve_threads(tmp_path) == 6
    monkeypatch.setenv("AV_THREADS", "3")
    assert core.resolve_threads(tmp_path) == 3 and core.resolve_threads(tmp_path, 9) == 9


def test_release_pool_logging_and_stage_buffer_settings(monkeypatch):
    released = []
    patch_engine(monkeypatch, "_get_aether_core", lambda: types.SimpleNamespace(release_pool=lambda: released.append(1)))
    core.release_native_pool()
    assert released == [1]
    core.setup_logging(verbose=False, silent=True)
    assert core.logger.level == logging.CRITICAL
    func = core._stage_buffer_cap_bytes
    monkeypatch.setenv("AV_STAGE_BUFFER_MB", "-5")
    default = func()
    assert default > 0
    monkeypatch.setenv("AV_STAGE_BUFFER_MB", "junk")
    assert func() == default
    monkeypatch.setenv("AV_STAGE_BUFFER_MB", "2")
    assert func() == 2 * 1024 * 1024


def test_ignore_files_skip_comments_and_blank_lines(tmp_path):
    (tmp_path / ".avignore").write_text("# note\n\nvenv/\n*.log\n")
    assert core.load_avignore_patterns(tmp_path) == ["venv", "*.log"]


def test_config_loading_survives_corruption_and_unstatable_files(tmp_path, monkeypatch, capsys):
    (tmp_path / ".av").mkdir()
    (tmp_path / ".av" / "config").write_text("{broken")
    cfg = core.load_config(tmp_path)
    assert cfg["lfs_threshold_mb"] == 50 and "Failed to load config" in capsys.readouterr().err
    original = type(tmp_path / "x").stat

    def flaky(self, *a, **k):
        if self.name == "config":
            raise OSError("gone")
        return original(self, *a, **k)

    monkeypatch.setattr(type(tmp_path), "stat", flaky)
    core.save_config(tmp_path, {"a": 1})
    assert str(tmp_path / ".av" / "config") not in core._config_cache


def test_remotes_resolve_by_name_and_by_session(tmp_path, monkeypatch):
    from python.av_engine import session_store

    monkeypatch.setattr(session_store, "load_session", lambda: None)
    cfg = {"remote_url": "http://a", "remote_api_token": "t", "remotes": {"b": {"url": "http://b", "token": "bt"}, "c": {}}}
    assert core.resolve_remote(tmp_path, cfg) == ("http://a", "t")
    assert core.resolve_remote(tmp_path, cfg, "b") == ("http://b", "bt")
    with pytest.raises(core.RemoteError):
        core.resolve_remote(tmp_path, cfg, "c")
    monkeypatch.setattr(session_store, "load_session", lambda: {"url": "http://a", "token": "sess"})
    assert core.resolve_remote(tmp_path, cfg) == ("http://a", "sess")


def test_code_pointer_from_a_real_git_checkout(tmp_path, monkeypatch):
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    (tmp_path / "f").write_text("1")
    git("add", "f")
    git("commit", "-m", "m")
    git("remote", "add", "origin", "https://example.com/r.git")
    (tmp_path / "f").write_text("2")
    pointer = core.capture_code_pointer(tmp_path)
    assert pointer["git_remote"] == "https://example.com/r.git" and pointer["dirty"] is True and pointer["git_sha"]
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError("no git")))
    assert core.capture_code_pointer(tmp_path) is None


def test_run_id_state_file_unreadable_means_no_run(tmp_path, monkeypatch):
    monkeypatch.delenv("AV_RUN_ID", raising=False)
    (tmp_path / ".av").mkdir()
    (tmp_path / ".av" / "run.json").write_text("{bad")
    assert core.resolve_run_id(tmp_path) is None


def test_remove_file_ignores_directory_cleanup_errors(tmp_path, monkeypatch):
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "f.txt").write_text("x")
    original = type(tmp_path).iterdir
    monkeypatch.setattr(type(tmp_path), "iterdir", lambda self: (_ for _ in ()).throw(OSError("busy")))
    core.remove_file_and_pointer(tmp_path, "d/f.txt")
    monkeypatch.setattr(type(tmp_path), "iterdir", original)
    assert not (tmp_path / "d" / "f.txt").exists()


def test_flush_forgets_queue_entries_whose_commit_file_is_gone(tmp_path):
    (tmp_path / ".av" / "commits").mkdir(parents=True)
    core.queue_pending_push(tmp_path, "a" * 40, "p/main")

    class Client:
        def server_available(self):
            return True

    assert core.flush_pending_push(tmp_path, Client()) == []


def test_ref_containment_does_not_loop_on_cycles(tmp_path):
    commits = tmp_path / ".av" / "commits"
    commits.mkdir(parents=True)
    (commits / "a.json").write_text(json.dumps({"parents": ["b"]}))
    (commits / "b.json").write_text(json.dumps({"parents": ["a", "a"]}))
    assert core._ref_contains(tmp_path, "a", "zzz") is False
    assert core._ref_contains(tmp_path, "a", "b") is True


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    return tmp_path


class Q:
    def __init__(self, answer):
        self.answer = answer

    def password(self, prompt):
        return types.SimpleNamespace(ask=lambda: self.answer)


@pytest.mark.parametrize("answer,expected_text", [("tok", "Token saved"), ("", "No token entered")])
def test_interactive_auth_prompt_saves_the_token_or_aborts(repo, monkeypatch, answer, expected_text):
    from python.av_engine import client as client_mod
    from python.av_cli import ui

    def deny(self):
        raise client_mod.AuthenticationError("401")

    monkeypatch.setattr(client_mod.VaultClient, "server_available", deny)
    monkeypatch.setattr(ui, "is_interactive", lambda: True)
    monkeypatch.setitem(sys.modules, "questionary", Q(answer))
    result = CliRunner().invoke(cli, ["gc"])
    assert expected_text in result.output and result.exit_code == 12
    if answer:
        assert json.loads((repo / ".av" / "config").read_text())["remote_api_token"] == "tok"


def test_interactive_auth_prompt_outside_a_repo_explains_where_to_save(tmp_path, monkeypatch):
    from python.av_engine import client as client_mod
    from python.av_cli import ui

    monkeypatch.chdir(tmp_path)
    group = cli
    ctx_cmd = click.Command("probe", callback=lambda: (_ for _ in ()).throw(client_mod.AuthenticationError("401")))
    group.add_command(ctx_cmd)
    try:
        monkeypatch.setattr(ui, "is_interactive", lambda: True)
        monkeypatch.setitem(sys.modules, "questionary", Q("tok"))
        patch_engine(monkeypatch, "find_repo_root", lambda: None)
        result = CliRunner().invoke(cli, ["probe"])
        assert "no .av repository found" in result.output and result.exit_code == 12
    finally:
        group.commands.pop("probe", None)
