"""daemon.DaemonServer internals: file-stamp drift, click error reporting inside the daemon, and the serve/run dispatch."""
import io
import sys

import click
import pytest
from click.testing import CliRunner

from python.av_cli import daemon as daemon_module
from python.av_engine.daemon_protocol import PROTOCOL_VERSION, ProtocolError, encode_frame
from python.av_cli.main import cli


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    return tmp_path


def request(server, argv, **kw):
    req = {"protocol": PROTOCOL_VERSION, "cli_version": "t", "token": server.token, "nonce": "n", "argv": argv,
           "cwd": ".", "env": {}, "isatty": {"stdout": False, "stderr": False}, "columns": None}
    req.update(kw)
    return req


def test_self_check_records_missing_files_and_tolerates_no_extension(repo, monkeypatch):
    server = daemon_module.DaemonServer(repo, "t")
    ghost = daemon_module.Path(repo / "ghost.py")
    monkeypatch.setattr(server, "_watched_files", lambda: [ghost])
    assert server._current_self_check() == ((str(ghost), None, None),)
    monkeypatch.setitem(sys.modules, "aether_core", None)
    files = server._watched_files()
    assert files and all(p.suffix == ".py" for p in files)


def test_a_click_exception_inside_the_daemon_becomes_stderr_and_an_exit_code(repo, monkeypatch):
    server = daemon_module.DaemonServer(repo, "t")

    @click.command()
    def boom():
        raise click.UsageError("nope", None)

    monkeypatch.setattr(cli, "main", lambda args, prog_name, standalone_mode: boom.main(args=[], standalone_mode=False))
    out = server.handle_request(request(server, ["status"]))
    assert out["exit_code"] == 2 and "nope" in out["stderr"]


def test_a_non_click_exception_is_reported_as_an_internal_error(repo, monkeypatch):
    server = daemon_module.DaemonServer(repo, "t")

    def explode(args, prog_name, standalone_mode):
        raise RuntimeError("kaput")

    monkeypatch.setattr(cli, "main", explode)
    out = server.handle_request(request(server, ["status"]))
    assert out["error"].startswith("internal:") and "kaput" in out["error"]


def test_serve_connection_ignores_a_client_that_vanished_before_the_reply(repo):
    server = daemon_module.DaemonServer(repo, "t")
    frame = io.BytesIO(encode_frame(request(server, ["status"])))
    closed = []

    def send(data):
        raise OSError("gone")

    daemon_module._serve_connection(server, frame.read, send, lambda: closed.append(1))
    assert closed == [1]


def test_serve_connection_drops_garbage_frames(repo):
    server = daemon_module.DaemonServer(repo, "t")
    closed = []

    def recv(n):
        raise ProtocolError("junk")

    daemon_module._serve_connection(server, recv, lambda b: None, lambda: closed.append(1))
    assert closed == [1]


@pytest.mark.parametrize("platform,expected", [("win32", "windows"), ("linux", "posix")])
def test_run_picks_the_platform_server(repo, monkeypatch, platform, expected):
    seen = []
    monkeypatch.setattr(daemon_module, "_start_should_stop_watchdog", lambda server: seen.append("watchdog"))
    monkeypatch.setattr(daemon_module, "run_windows", lambda server: seen.append("windows"))
    monkeypatch.setattr(daemon_module, "run_posix", lambda server: seen.append("posix"))
    monkeypatch.setattr(sys, "platform", platform)
    daemon_module.run(repo, "t")
    assert seen == ["watchdog", expected]
