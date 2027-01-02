"""daemon_client: every reason the daemon path is abandoned, the spawn variants and the lock handling, with the transport faked."""
import hmac
import io
import json
import os
import socket
import sys
import time

import pytest

from python.av_engine import daemon_client as dc
from python.av_engine import daemon_common
from python.av_engine.daemon_protocol import PROTOCOL_VERSION, encode_frame

VERSION = "9.9.9"


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("AV_DAEMON_MODE", "auto")
    monkeypatch.delenv("AV_NO_DAEMON", raising=False)
    path = daemon_common.state_file(tmp_path, PROTOCOL_VERSION, VERSION)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"endpoint": "ep", "pid": 4242}))
    path.with_suffix(".key").write_text("secret")
    return tmp_path, path


class Conn:
    def __init__(self, reply=b"", fail_send=False):
        self._buf = io.BytesIO(reply)
        self.fail_send, self.closed = fail_send, False

    def sendall(self, data):
        if self.fail_send:
            raise OSError("broken pipe")

    def recv(self, n):
        return self._buf.read(n)

    def close(self):
        self.closed = True


def framed(obj):
    return encode_frame(obj)


def test_debug_goes_to_stderr_only_when_enabled(monkeypatch, capsys):
    monkeypatch.setenv("AV_DAEMON_DEBUG", "1")
    dc._debug("hello")
    assert "[av daemon] hello" in capsys.readouterr().err
    monkeypatch.setenv("AV_DAEMON_DEBUG", "0")
    dc._debug("quiet")
    assert capsys.readouterr().err == ""


def test_missing_token_or_state_means_no_daemon(state, monkeypatch):
    root, path = state
    path.with_suffix(".key").unlink()
    assert dc._read_token(root, VERSION) is None
    assert dc.call_daemon(root, VERSION, ["status"]) is None
    path.unlink()
    assert dc.call_daemon(root, VERSION, ["status"]) is None


def test_connect_failure_cleans_the_stale_state(state, monkeypatch):
    root, path = state

    def refuse(endpoint):
        raise dc.DaemonUnavailable("nobody home")

    monkeypatch.setattr(dc, "_connect", refuse)
    assert dc.call_daemon(root, VERSION, ["status"]) is None
    assert not path.exists() and not path.with_suffix(".key").exists()


def mac(nonce):
    return hmac.new(b"secret", nonce.encode(), "sha256").hexdigest()


def test_call_daemon_response_handling(state, monkeypatch):
    root, path = state
    captured = {}

    def run(reply_builder):
        conn = Conn()
        monkeypatch.setattr(dc, "_connect", lambda endpoint: conn)

        def fake_build(**kw):
            captured["nonce"] = kw["nonce"]
            return {"hello": "world"}

        monkeypatch.setattr(dc, "build_request", fake_build)
        monkeypatch.setattr(dc, "decode_frame", lambda recv: reply_builder(captured["nonce"]))
        out = dc.call_daemon(root, VERSION, ["status"])
        assert conn.closed
        return out

    good = {"exit_code": 0}
    assert run(lambda nonce: {**good, "server_nonce_mac": mac(nonce)})["exit_code"] == 0
    assert run(lambda nonce: {"error": "boom"}) is None and path.exists()
    assert run(lambda nonce: {"exit_code": 0, "server_nonce_mac": "forged"}) is None
    assert run(lambda nonce: {"error": "version_skew"}) is None and not path.exists()


def test_call_daemon_survives_protocol_and_io_errors(state, monkeypatch):
    root, path = state
    from python.av_engine.daemon_protocol import ProtocolError

    monkeypatch.setattr(dc, "_connect", lambda endpoint: Conn(fail_send=True))
    assert dc.call_daemon(root, VERSION, ["status"]) is None

    def bad_frame(recv):
        raise ProtocolError("garbled")

    monkeypatch.setattr(dc, "_connect", lambda endpoint: Conn())
    monkeypatch.setattr(dc, "decode_frame", bad_frame)
    assert dc.call_daemon(root, VERSION, ["status"]) is None


def test_discovery_write_tolerates_a_state_without_endpoint(tmp_path):
    dc._maybe_write_launcher_discovery(tmp_path, VERSION, {"pid": 1})


def test_read_status_confirms_liveness(state, monkeypatch):
    root, path = state
    monkeypatch.setattr(dc, "_connect", lambda endpoint: Conn())
    assert dc.read_status(root, VERSION)["pid"] == 4242

    def refuse(endpoint):
        raise dc.DaemonUnavailable("x")

    monkeypatch.setattr(dc, "_connect", refuse)
    assert dc.read_status(root, VERSION) is None


def test_connect_posix_success_and_failure(monkeypatch):
    events = []

    class Sock:
        def __init__(self, *a):
            events.append("make")

        def settimeout(self, t):
            events.append(("timeout", t))

        def connect(self, endpoint):
            if endpoint == "bad":
                raise OSError("refused")

        def close(self):
            events.append("close")

    monkeypatch.setattr(dc.socket, "socket", Sock, raising=True)
    monkeypatch.setattr(dc.socket, "AF_UNIX", 1, raising=False)
    assert isinstance(dc._connect_posix("ok"), Sock)
    with pytest.raises(dc.DaemonUnavailable):
        dc._connect_posix("bad")
    assert "close" in events


def test_connect_dispatches_by_platform(monkeypatch):
    monkeypatch.setattr(dc, "_connect_posix", lambda endpoint: ("posix", endpoint))
    monkeypatch.setattr(sys, "platform", "linux")
    assert dc._connect("e") == ("posix", "e")


@pytest.mark.skipif(sys.platform != "win32", reason="named pipes")
def test_windows_pipe_connection_wraps_a_binary_file(tmp_path):
    target = tmp_path / "pipe.bin"
    target.write_bytes(b"")
    conn = dc._WindowsPipeConn(str(target))
    conn.sendall(b"abc")
    conn.close()
    conn.close()
    assert target.read_bytes() == b"abc"
    with pytest.raises(dc.DaemonUnavailable):
        dc._WindowsPipeConn(str(tmp_path / "missing" / "pipe"))
    reader = dc._WindowsPipeConn(str(target))
    assert reader.recv(2) == b"ab" and reader.recv(10) == b"c" and reader.recv(1) == b""
    reader.close()


def test_spawn_detached_posix_and_both_windows_variants(monkeypatch):
    import subprocess

    calls = []

    def popen(args, **kw):
        calls.append(kw)
        if kw.get("creationflags", 0) & 0x01000000 and len(calls) == 1 and fail_breakaway[0]:
            raise PermissionError("job forbids breakaway")

    fail_breakaway = [False]
    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(sys, "platform", "linux")
    dc.spawn_detached(["x"])
    assert calls[-1].get("start_new_session") is True
    monkeypatch.setattr(sys, "platform", "win32")
    calls.clear()
    dc.spawn_detached(["x"])
    assert len(calls) == 1
    calls.clear()
    fail_breakaway[0] = True
    dc.spawn_detached(["x"])
    assert len(calls) == 2 and not calls[1]["creationflags"] & 0x01000000


def test_auto_spawn_lock_handling(state, monkeypatch):
    root, _ = state
    spawned = []
    monkeypatch.setattr(dc, "read_status", lambda r, v: None)
    monkeypatch.setattr(dc, "spawn_detached", lambda args: spawned.append(args))
    lock = daemon_common.lock_file(root, PROTOCOL_VERSION, VERSION)
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("1")
    assert dc.maybe_auto_spawn(root, VERSION) is False and not spawned
    old = time.time() - 3600
    os.utime(lock, (old, old))
    assert dc.maybe_auto_spawn(root, VERSION, idle_timeout=5) is True
    assert spawned[0][-1] == "5"
    lock.unlink(missing_ok=True)
    lock.write_text("1")
    real_unlink = type(lock).unlink

    def boom(self, *a, **k):
        raise OSError("locked")

    os.utime(lock, (old, old))
    monkeypatch.setattr(type(lock), "unlink", boom)
    assert dc.maybe_auto_spawn(root, VERSION) is False
    monkeypatch.setattr(type(lock), "unlink", real_unlink)
    assert socket
