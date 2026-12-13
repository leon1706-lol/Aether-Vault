"""core.py edge paths: native loader, thread resolution, config IO, auth retry prompt, provenance."""
import logging
import os
import subprocess
import sys
import types

import click
import pytest
from click.testing import CliRunner

from python.av_cli import core


def test_native_loader_tolerates_missing_extension(monkeypatch):
    monkeypatch.setattr(core, "_aether_core", None)
    monkeypatch.setattr(core, "_aether_core_load_attempted", False)
    monkeypatch.setitem(sys.modules, "aether_core", None)
    assert core._get_aether_core() is None
    assert core._aether_core_load_attempted is True
    monkeypatch.setattr(core, "_aether_core_load_attempted", False)
    fake = types.SimpleNamespace()
    monkeypatch.setitem(sys.modules, "aether_core", fake)
    assert core._get_aether_core() is fake


def test_release_pool_calls_native(monkeypatch):
    calls = []
    monkeypatch.setattr(core, "_get_aether_core", lambda: types.SimpleNamespace(release_pool=lambda: calls.append(1)))
    core.release_native_pool()
    assert calls == [1]


def test_cpu_count_fallbacks(monkeypatch):
    monkeypatch.delattr(os, "process_cpu_count", raising=False)
    monkeypatch.setattr(os, "sched_getaffinity", lambda pid: {0, 1, 2}, raising=False)
    assert core.cpu_count_for_threading() == 3

    def broken(pid):
        raise OSError

    monkeypatch.setattr(os, "sched_getaffinity", broken, raising=False)
    monkeypatch.setattr(os, "cpu_count", lambda: None)
    assert core.cpu_count_for_threading() == 1
    monkeypatch.setattr(os, "process_cpu_count", lambda: 6, raising=False)
    assert core.cpu_count_for_threading() == 6


def test_resolve_threads_sources(tmp_path, monkeypatch):
    (tmp_path / ".av").mkdir()
    monkeypatch.delenv("AV_THREADS", raising=False)
    assert core.resolve_threads(None, 5) == 5
    monkeypatch.setenv("AV_THREADS", "junk")
    monkeypatch.setattr(core, "load_config", lambda root: {"threads": 3})
    assert core.resolve_threads(tmp_path) == 3
    monkeypatch.setattr(core, "load_config", lambda root: (_ for _ in ()).throw(RuntimeError()))
    from python.av_cli import perfprofile

    monkeypatch.setattr(perfprofile, "profile_value", lambda name, default: 4)
    assert core.resolve_threads(tmp_path) == 4
    monkeypatch.setattr(perfprofile, "profile_value", lambda name, default: "x")
    assert core.resolve_threads(tmp_path) == 0


def test_setup_logging_silent_and_stage_buffer(monkeypatch):
    core.setup_logging(False, True)
    assert core.logger.level == logging.CRITICAL
    monkeypatch.setenv("AV_STAGE_BUFFER_MB", "x")
    assert core._stage_buffer_cap_bytes() > 0
    monkeypatch.setenv("AV_STAGE_BUFFER_MB", "0")
    assert core._stage_buffer_cap_bytes() > 0
    monkeypatch.setenv("AV_STAGE_BUFFER_MB", "2")
    assert core._stage_buffer_cap_bytes() == 2 * 1024 * 1024


def test_avignore_skips_comments(tmp_path):
    (tmp_path / ".avignore").write_text("# c\n\nvenv/\n*.log\n")
    assert core.load_avignore_patterns(tmp_path) == ["venv", "*.log"]


def test_config_corrupt_and_stat_failure(tmp_path, monkeypatch, capsys):
    (tmp_path / ".av").mkdir()
    (tmp_path / ".av" / "config").write_text("{broken")
    cfg = core.load_config(tmp_path)
    assert cfg["remote_url"] == "http://localhost:8000" and "Failed to load config" in capsys.readouterr().err
    original = type(tmp_path / "x").stat

    def flaky(self, *a, **k):
        if self.name == "config":
            raise OSError("gone")
        return original(self, *a, **k)

    core._config_cache[str(tmp_path / ".av" / "config")] = (0, 0, {})
    monkeypatch.setattr(type(tmp_path), "stat", flaky)
    core.save_config(tmp_path, {"a": 1})
    assert str(tmp_path / ".av" / "config") not in core._config_cache


def test_registry_corrupt_returns_defaults(tmp_path):
    (tmp_path / ".av").mkdir()
    (tmp_path / ".av" / "registry.json").write_text("{nope")
    assert core.load_registry(tmp_path) == {"tags": [], "metrics": []}


def test_run_id_state_corrupt(tmp_path, monkeypatch):
    (tmp_path / ".av").mkdir()
    monkeypatch.delenv("AV_RUN_ID", raising=False)
    (tmp_path / ".av" / "run.json").write_text("{nope")
    assert core.resolve_run_id(tmp_path) is None


def test_code_pointer(tmp_path, monkeypatch):
    answers = iter(["abc123\n", "git@x:y.git\n", " M f\n"])
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout=next(answers)))
    assert core.capture_code_pointer(tmp_path) == {"git_remote": "git@x:y.git", "git_sha": "abc123", "dirty": True}
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout=""))
    assert core.capture_code_pointer(tmp_path) is None
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError()))
    assert core.capture_code_pointer(tmp_path) is None


def test_resolve_remote_named_and_session(tmp_path, monkeypatch):
    cfg = {"remote_url": "http://a", "remote_api_token": "ta",
           "remotes": {"b": {"url": "http://b", "token": "tb"}, "c": {}}}
    from python.av_cli import session_store

    monkeypatch.setattr(session_store, "load_session", lambda: None)
    assert core.resolve_remote(tmp_path, cfg, "b") == ("http://b", "tb")
    with pytest.raises(core.RemoteError):
        core.resolve_remote(tmp_path, cfg, "c")
    with pytest.raises(core.RemoteError):
        core.resolve_remote(tmp_path, cfg, "missing")
    monkeypatch.setattr(session_store, "load_session", lambda: {"url": "http://a", "token": "sess"})
    assert core.resolve_remote(tmp_path, cfg) == ("http://a", "sess")
    assert core.resolve_remote(tmp_path, cfg, "b") == ("http://b", "tb")


class AuthRaiser(click.Group):
    pass


def _auth_cli(monkeypatch):
    from python.av_cli import client as client_mod

    @click.group(cls=core._AuthRetryGroup)
    def g():
        pass

    @g.command()
    def boom():
        raise client_mod.AuthenticationError("401")

    return g


def test_auth_retry_prompt_flow(tmp_path, monkeypatch):
    from python.av_cli import ui

    g = _auth_cli(monkeypatch)
    monkeypatch.chdir(tmp_path)
    assert CliRunner().invoke(g, ["--help"]).exit_code == 0
    monkeypatch.setattr(ui, "is_interactive", lambda: False)
    assert CliRunner().invoke(g, ["boom"]).exit_code == 12
    monkeypatch.setattr(ui, "is_interactive", lambda: True)
    import questionary

    class Q:
        def __init__(self, answer):
            self.answer = answer

        def ask(self):
            return self.answer

    monkeypatch.setattr(questionary, "password", lambda msg: Q(""))
    assert CliRunner().invoke(g, ["boom"]).exit_code == 12
    monkeypatch.setattr(questionary, "password", lambda msg: Q("newtok"))
    out = CliRunner().invoke(g, ["boom"])
    assert "no .av repository found" in out.output.replace("\n", " ") and out.exit_code == 12
    (tmp_path / ".av").mkdir()
    core.save_config(tmp_path, {"remote_url": "http://x"})
    saved = CliRunner().invoke(g, ["boom"])
    assert "Token saved" in saved.output
    assert core.load_config(tmp_path)["remote_api_token"] == "newtok"
