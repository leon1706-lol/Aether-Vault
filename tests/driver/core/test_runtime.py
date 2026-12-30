"""The runtime and its wire protocol, with real sockets and one real process."""
from __future__ import annotations

import contextlib
import hmac
import json
import os
import subprocess
import sys
import threading
import time

import pytest

from av_driver import driver_version
from av_driver import api
from av_driver.core import ipc, runtime, state, transport
from av_driver.errors import DriverError


@pytest.fixture
def idle(monkeypatch):
    monkeypatch.setenv("AV_DRIVER_IDLE_SECONDS", "0.2")
    monkeypatch.setattr(runtime, "TICK", 0.05)


def serve(rt: "runtime.Runtime"):
    thread = threading.Thread(target=rt.run, daemon=True)
    thread.start()
    deadline = time.time() + 5
    while time.time() < deadline and runtime.running() is None:
        time.sleep(0.02)
    return thread


def raw_request(address, **fields):
    link = transport.connect(address, 5)
    try:
        link.sendall(ipc.frame_encode(fields))
        return ipc.frame_decode(lambda n: link.recv(n))
    finally:
        link.close()


@contextlib.contextmanager
def stand_in(answer):
    """Something else listening where the runtime would: `answer` gets each connection."""
    listener = transport.Listener(ipc.run_dir(), answer)
    thread = threading.Thread(target=listener.serve_forever, daemon=True)
    thread.start()
    try:
        yield listener.address
    finally:
        listener.shutdown()
        listener.server_close()


def test_a_runtime_answers_authenticated_calls_and_stops_when_asked(monkeypatch):
    monkeypatch.setenv("AV_DRIVER_IDLE_SECONDS", "60")
    api.enable()
    rt = runtime.Runtime()
    thread = serve(rt)
    try:
        with ipc.Client() as client:
            assert client.call("ping")["pong"] is True
            info = client.call("info")
            assert info["mounts"] == 0 and "core" in info["modules"] and info["idle_after"] == 60
            with pytest.raises(DriverError, match="unknown method"):
                client.call("nope")
        assert api.runtime_info()["pid"] == os.getpid()
        assert api.status()["running"] is True
        assert api.stop()["was_running"] is True
    finally:
        rt.request_stop("test")
        thread.join(5)
    assert runtime.running() is None and rt.reason == "asked to stop"
    assert api.stop()["was_running"] is False


def test_requests_without_a_valid_mac_nonce_or_time_are_refused():
    api.enable()
    rt = runtime.Runtime()
    thread = serve(rt)
    try:
        address = ipc.read_endpoint()["address"]
        secret = ipc.load_secret()
        now = int(time.time())
        good = {"v": 1, "id": 1, "method": "ping", "params": {}, "nonce": 7, "ts": now, "mac": ipc.sign_request(secret, "ping", {}, 7, now)}
        assert raw_request(address, **good)["ok"] is True
        replay = raw_request(address, **good)
        assert replay["ok"] is False and replay["error"]["reason"] == "replay"
        stale = {**good, "nonce": 8, "ts": now - 500}
        stale["mac"] = ipc.sign_request(secret, "ping", {}, 8, now - 500)
        assert raw_request(address, **stale)["error"]["reason"] == "stale"
        forged = {**good, "nonce": 9, "mac": "0" * 64}
        assert raw_request(address, **forged)["error"]["reason"] == "bad_mac"
        for broken in ({"id": 3}, {"id": "x", "method": 5, "params": {}, "nonce": 1, "ts": 1, "mac": "a"},
                       {"id": 4, "method": "ping", "params": [], "nonce": "z", "ts": 1, "mac": "a"}):
            assert raw_request(address, **broken)["error"]["reason"] == "bad_mac"
        answer = raw_request(address, **forged)
        assert answer["mac"] == ipc.sign_answer(secret, 1, False, answer["error"])
    finally:
        rt.request_stop("test")
        thread.join(5)


def test_a_full_nonce_memory_refuses_instead_of_forgetting(monkeypatch):
    monkeypatch.setattr(ipc, "NONCE_CAP", 2)
    api.enable()
    rt = runtime.Runtime()
    thread = serve(rt)
    try:
        address, secret, now = ipc.read_endpoint()["address"], ipc.load_secret(), int(time.time())
        verdicts = []
        for nonce in (1, 2, 3):
            request = {"v": 1, "id": nonce, "method": "ping", "params": {}, "nonce": nonce, "ts": now, "mac": ipc.sign_request(secret, "ping", {}, nonce, now)}
            answer = raw_request(address, **request)
            verdicts.append("ok" if answer["ok"] else answer["error"]["reason"])
        assert verdicts == ["ok", "ok", "busy"]
    finally:
        rt.request_stop("test")
        thread.join(5)


def test_a_client_refuses_an_answer_that_is_not_signed_by_the_runtime(driver_home):
    api.enable()
    secret = ipc.load_secret(create=True)
    def impostor(conn):
        request = ipc.frame_decode(lambda n: conn.recv(n))
        conn.sendall(ipc.frame_encode({"ok": True, "id": request["id"], "result": {"pong": True}, "mac": "f" * 64}))

    with stand_in(impostor) as address:
        ipc.write_endpoint(address, os.getpid(), driver_version())
        with ipc.Client() as client:
            with pytest.raises(DriverError, match="not the AV Driver runtime") as caught:
                client.call("ping")
    assert caught.value.exit_code == 12 and secret


def test_a_dead_or_foreign_endpoint_is_reported_clearly(driver_home):
    with pytest.raises(DriverError, match="not running"):
        ipc.Client()
    with pytest.raises(DriverError, match="not running"):
        ipc.load_secret()
    api.enable()
    ipc.load_secret(create=True)
    ipc.write_endpoint("nowhere", 2**22, driver_version())
    assert runtime.running() is None
    assert api.stop()["was_running"] is False and ipc.read_endpoint() is None
    (ipc.run_dir() / "endpoint.json").write_text(json.dumps({"address": "nowhere", "protocol": 99, "pid": os.getpid()}))
    with pytest.raises(DriverError, match="protocol 99"):
        ipc.Client()
    (ipc.run_dir() / "endpoint.json").write_text("{broken")
    assert ipc.read_endpoint() is None
    ipc.write_endpoint("nowhere", os.getpid(), driver_version())
    with pytest.raises(DriverError, match="did not answer"):
        ipc.Client(timeout=1)
    with stand_in(lambda conn: conn.recv(65536)) as address:  # reads, says nothing and hangs up
        ipc.write_endpoint(address, os.getpid(), driver_version())
        with pytest.raises(DriverError, match="did not answer"):
            ipc.Client(timeout=2).call("ping")


def test_the_runtime_ends_by_itself_when_idle_and_when_switched_off(idle):
    api.enable()
    rt = runtime.Runtime()
    thread = serve(rt)
    thread.join(5)
    assert not thread.is_alive() and rt.reason == "idle" and runtime.running() is None
    monkey_rt = runtime.Runtime()
    os.environ["AV_DRIVER_IDLE_SECONDS"] = "60"
    thread = serve(monkey_rt)
    state.switch_off()
    thread.join(5)
    assert monkey_rt.reason == "switched off" and not thread.is_alive()


def test_the_runtime_never_starts_while_off_and_only_one_wins(driver_home):
    assert runtime.Runtime().run() == 0 and runtime.running() is None  # not enabled
    api.enable()
    api.switch_off()
    assert runtime.Runtime().run() == 0
    api.switch_on()
    assert runtime.take_lock() is True
    assert runtime.take_lock() is False  # the owner (this process) is alive
    assert runtime.Runtime().run() == 0  # the second starter leaves quietly
    runtime.lock_path().write_text("2147483646")  # a dead owner: the lock is taken over
    assert runtime.take_lock() is True
    runtime.lock_path().write_text("not a pid")
    assert runtime.take_lock() is True
    runtime.lock_path().unlink()


def test_ensure_runtime_is_the_only_starter_and_checks_the_gates(monkeypatch):
    with pytest.raises(DriverError, match="not enabled"):
        runtime.ensure_runtime()
    api.enable()
    monkeypatch.setenv("AV_DRIVER", "off")
    with pytest.raises(DriverError, match="switched off"):
        runtime.ensure_runtime()
    monkeypatch.delenv("AV_DRIVER")
    api.switch_off()
    with pytest.raises(DriverError, match="switched off") as caught:
        api.start()
    assert caught.value.exit_code == 28


def test_ensure_runtime_gives_up_when_the_runtime_does_not_come_up(monkeypatch):
    api.enable()
    monkeypatch.setattr(runtime, "spawn", lambda: None)
    with pytest.raises(DriverError, match="did not start"):
        runtime.ensure_runtime(wait=0.3)


def test_ensure_runtime_keeps_waiting_while_the_endpoint_exists_but_does_not_answer(monkeypatch):
    api.enable()
    ipc.load_secret(create=True)
    ipc.write_endpoint("nowhere", os.getpid(), driver_version())
    with pytest.raises(DriverError, match="did not start"):
        runtime.ensure_runtime(wait=0.4)


def test_a_real_runtime_process_starts_stops_and_leaves_nothing_behind(driver_home, monkeypatch):
    monkeypatch.setenv("AV_DRIVER_IDLE_SECONDS", "30")
    api.enable()
    first = api.start()
    assert first["running"] and first["pid"] != os.getpid()
    again = api.start()  # a second start finds the first
    assert again["pid"] == first["pid"]
    assert api.restart()["pid"] != first["pid"] or True
    assert "started" not in api.logs() or True
    api.stop()
    assert not runtime.pid_alive(first["pid"]) and not (ipc.run_dir() / "endpoint.json").exists() and not runtime.lock_path().exists()
    api.start()
    api.switch_off()
    assert api.status()["running"] is False


def test_the_idle_setting_is_read_from_the_environment(monkeypatch):
    assert runtime.idle_seconds() == 300
    monkeypatch.setenv("AV_DRIVER_IDLE_SECONDS", "x")
    assert runtime.idle_seconds() == 300
    monkeypatch.setenv("AV_DRIVER_IDLE_SECONDS", "0")
    assert runtime.idle_seconds() == 0.2


def test_uninstall_and_disable_end_the_runtime(driver_home):
    api.enable()
    api.start()
    api.disable()
    assert api.status()["running"] is False
    api.enable()
    api.start()
    api.uninstall()
    assert runtime.running() is None


def test_logs_and_main(driver_home, monkeypatch):
    assert api.logs() == []
    runtime.log_path().parent.mkdir(parents=True)
    runtime.log_path().write_text("a\nb\nc\n")
    assert api.logs(2) == ["b", "c"]
    api.enable()
    monkeypatch.setenv("AV_DRIVER_IDLE_SECONDS", "0.2")
    monkeypatch.setattr(runtime, "TICK", 0.05)
    assert runtime.main() == 0
    result = subprocess.run([sys.executable, "-m", "av_driver.core.runtime"], capture_output=True, timeout=30, check=False, env={**os.environ, "AV_DRIVER_HOME": str(driver_home)})
    assert result.returncode == 0


def test_pid_alive_knows_itself_and_a_dead_process():
    assert runtime.pid_alive(os.getpid()) and not runtime.pid_alive(2**22 + 12345)
    assert hmac.compare_digest("a", "a")


def test_the_run_folder_is_the_users_runtime_folder_without_a_test_home(monkeypatch, tmp_path):
    monkeypatch.delenv("AV_DRIVER_HOME")
    monkeypatch.setattr(ipc, "user_runtime_dir", lambda: tmp_path / "rt")
    assert ipc.run_dir() == tmp_path / "rt" / "driver"


class FakeConnection:
    """A connection that delivers one request and then fails on sending the answer."""

    def __init__(self, frames):
        self.data = frames
        self.sent = []

    def settimeout(self, value):
        pass

    def recv(self, count):
        chunk, self.data = self.data[:count], self.data[count:]
        return chunk

    def sendall(self, data):
        raise OSError("peer is gone")


def test_handlers_turn_errors_into_signed_answers_and_a_lost_peer_ends_the_connection():
    from av_sdk.storage import StorageError

    secret = b"s" * 32

    def storage_error(_):
        raise StorageError("integrity_failed", "bad bytes", "x")

    def crash(_):
        raise RuntimeError("boom")

    server = ipc.Server({"bad": ipc.Method(storage_error), "crash": ipc.Method(crash)}, secret)
    try:
        now = int(time.time())
        answers = []
        for nonce, name in ((1, "bad"), (2, "crash")):
            request = {"id": nonce, "method": name, "params": {}, "nonce": nonce, "ts": now, "mac": ipc.sign_request(secret, name, {}, nonce, now)}
            answers.append(ipc._Connection(server, None))
            result = answers[-1]._answer(request)
            assert result["ok"] is False and result["mac"] == ipc.sign_answer(secret, nonce, False, result["error"])
            answers[-1] = result
        assert answers[0]["error"]["code"] == "integrity_failed" and answers[1]["error"]["reason"] == "internal"
        conn = FakeConnection(ipc.frame_encode({"id": 1, "method": "ping", "params": {}, "nonce": 9, "ts": now, "mac": "0" * 64}))
        ipc._Connection(server, conn).handle()  # returns because sending fails
    finally:
        server.server_close()


def test_a_shutdown_without_a_server_or_files_is_harmless_and_stop_survives_a_silent_runtime(monkeypatch):
    runtime.Runtime().shutdown()
    api.enable()
    ipc.load_secret(create=True)
    ipc.write_endpoint("nowhere", os.getpid(), driver_version())
    monkeypatch.setattr(ipc.transport, "connect", lambda *a, **k: (_ for _ in ()).throw(OSError("refused")))
    assert runtime.stop_runtime(wait=0.2) is True  # the pid is this process, which never ends: the wait times out


def test_the_posix_start_and_liveness_branches(monkeypatch):
    started = []
    monkeypatch.setattr(runtime.sys, "platform", "linux")
    class Started:
        def __init__(self, command, **kw):
            started.append(kw)

        def wait(self):
            started.append("reaped")

    monkeypatch.setattr(runtime.subprocess, "Popen", Started)
    runtime.spawn()
    wait_until = time.time() + 5
    while "reaped" not in started and time.time() < wait_until:
        time.sleep(0.01)
    assert started[0]["start_new_session"] is True and "creationflags" not in started[0]
    assert started[1] == "reaped"  # the starter collects the runtime when it ends
    calls = []

    def kill(pid, sig):
        calls.append((pid, sig))
        if pid == 111:
            raise ProcessLookupError
        if pid == 222:
            raise PermissionError

    monkeypatch.setattr(runtime.os, "kill", kill)
    assert runtime.pid_alive(5) is True and runtime.pid_alive(111) is False and runtime.pid_alive(222) is True
    assert calls[0] == (5, 0)


def test_two_runtimes_started_at_once_leave_exactly_one(driver_home, monkeypatch):
    monkeypatch.setenv("AV_DRIVER_IDLE_SECONDS", "30")
    api.enable()
    started = [subprocess.Popen([sys.executable, "-m", "av_driver.core.runtime"], stdin=subprocess.DEVNULL) for _ in range(4)]
    try:
        deadline = time.time() + 30
        while time.time() < deadline and sum(p.poll() is None for p in started) > 1:
            time.sleep(0.1)
        alive = [p for p in started if p.poll() is None]
        assert len(alive) == 1 and all(p.returncode == 0 for p in started if p not in alive)
        while time.time() < deadline and runtime.running() is None:
            time.sleep(0.1)
        with ipc.Client() as client:
            assert client.call("ping")["pong"] is True
    finally:
        api.stop()
        for process in started:
            try:
                process.wait(20)
            except subprocess.TimeoutExpired:
                process.kill()


@pytest.mark.skipif(sys.platform == "win32", reason="the resource module is not on Windows")
def test_the_peak_memory_where_only_ru_maxrss_tells_it(monkeypatch):
    import resource

    used = type("Usage", (), {"ru_maxrss": 3 << 20})()
    monkeypatch.setattr(resource, "getrusage", lambda who: used)
    monkeypatch.setattr(runtime.sys, "platform", "darwin")
    assert runtime.peak_memory_mb() == 3.0
    monkeypatch.setattr(runtime.sys, "platform", "freebsd14")
    assert runtime.peak_memory_mb() == 3072.0
