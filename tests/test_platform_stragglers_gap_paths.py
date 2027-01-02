"""Platform-specific fall-throughs exercised with fakes so every OS covers them: daemon loops, memory probes, runtime dirs, tag decorations."""
import io
import sys
import types
from pathlib import Path

import pytest

from python.av_cli import daemon as daemon_module
from python.av_engine import history
from python.av_engine import daemon_common
from python.av_server import sysres


def test_watched_files_without_the_native_core(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "aether_core", None)
    server = daemon_module.DaemonServer(tmp_path, "v-no-core", idle_timeout=5)
    assert server._watched_files() and all(p.suffix == ".py" for p in server._watched_files())


def test_windows_loop_tolerates_a_client_that_connected_early(tmp_path, monkeypatch):
    calls = []
    fake = types.SimpleNamespace(NULL=0, ConnectNamedPipe=lambda h, n: (_ for _ in ()).throw(OSError("already connected")),
                                 ReadFile=lambda h, n: (b"", 0), WriteFile=lambda h, b: None,
                                 CloseHandle=lambda h: calls.append(("close", h)))
    monkeypatch.setitem(sys.modules, "_winapi", fake)
    monkeypatch.setattr(daemon_module, "_create_pipe", lambda api, name, first: "pipe-first" if first else "pipe-next")
    monkeypatch.setattr(daemon_module, "_serve_connection", lambda server, recv, send, tick: calls.append("served"))
    stops = iter([False, True])
    server = types.SimpleNamespace(repo_root=tmp_path, cli_version="v", warm_up=lambda: None,
                                   write_state_file=lambda name: None, release_spawn_lock=lambda: None,
                                   should_stop=lambda: next(stops), cleanup_state_files=lambda: calls.append("cleaned"))
    daemon_module.run_windows(server)
    assert calls == ["served", ("close", "pipe-first"), "cleaned"]


@pytest.mark.skipif(sys.platform == "win32", reason="unix sockets")
def test_a_second_posix_daemon_defers_to_the_one_already_serving(tmp_path, monkeypatch):
    import socket

    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    sock_path = daemon_common.posix_socket_path(tmp_path, daemon_module.PROTOCOL_VERSION, "v-dup")
    sock_path.parent.mkdir(parents=True, exist_ok=True)
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(sock_path))
    listener.listen(1)
    try:
        server = daemon_module.DaemonServer(tmp_path, "v-dup", idle_timeout=5)
        daemon_module.run_posix(server)
        assert sock_path.exists()
    finally:
        listener.close()


def test_runtime_dir_prefers_xdg_and_source_marker_survives_resolve_errors(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    assert daemon_common.user_runtime_dir() == tmp_path / "aether-vault"

    def broken(self, strict=False):
        raise OSError("cannot resolve")

    monkeypatch.setattr(Path, "resolve", broken)
    assert daemon_common._av_cli_source_marker() == daemon_common.__file__


def test_memory_probes_on_each_platform(monkeypatch):
    resource = types.SimpleNamespace(getrusage=lambda who: types.SimpleNamespace(ru_maxrss=1234), RUSAGE_SELF=0)
    monkeypatch.setitem(sys.modules, "resource", resource)
    monkeypatch.setattr(sys, "platform", "darwin")
    assert sysres.current_rss_bytes() == 1234 and sysres.peak_rss_bytes() == 1234
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sysres, "_win_memory", lambda: None)
    assert sysres.current_rss_bytes() is None and sysres.peak_rss_bytes() is None
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr("builtins.open", lambda *a, **k: (_ for _ in ()).throw(OSError("no proc")))
    assert sysres.current_rss_bytes() is None and sysres.peak_rss_bytes() is None


def test_proc_status_without_the_key(monkeypatch):
    monkeypatch.setattr("builtins.open", lambda *a, **k: io.StringIO("VmRSS:\t10 kB\n"))
    assert sysres._proc_status_bytes("VmHWM") is None


def test_windows_memory_reports_failure_as_none(monkeypatch):
    import ctypes

    class Fn:
        def __init__(self, result):
            self.result = result

        def __call__(self, *args):
            return self.result

    windll = types.SimpleNamespace(kernel32=types.SimpleNamespace(GetCurrentProcess=Fn(1)),
                                   psapi=types.SimpleNamespace(GetProcessMemoryInfo=Fn(0)))
    monkeypatch.setattr(ctypes, "windll", windll, raising=False)
    assert sysres._win_memory() is None


def test_tags_decorate_their_target_commit(tmp_path, monkeypatch):
    from python.av_engine import refs

    (tmp_path / ".av" / "refs" / "heads").mkdir(parents=True)
    monkeypatch.setattr(refs, "tag_names", lambda root: ["v1", "dangling"])
    monkeypatch.setattr(refs, "read_tag", lambda root, name: {"target": "abc123"} if name == "v1" else None)
    assert history.collect_branch_decorations(tmp_path) == {"abc123": ["tag: v1"]}
