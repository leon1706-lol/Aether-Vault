# ruff: noqa: F811
"""Native launcher (POSIX build): every discovery, connect, framing and authentication failure falls back to Python with a named reason."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_launcher_native import LAUNCHER, _clean_env, _info, native_repo  # noqa: E402,F401
from python.av_engine import daemon_common  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform == "win32" or LAUNCHER is None, reason="POSIX native launcher only")


def frame(obj) -> bytes:
    body = json.dumps(obj).encode()
    return struct.pack(">I", len(body)) + body


def read_request(conn) -> dict | None:
    header = b""
    while len(header) < 4:
        chunk = conn.recv(4 - len(header))
        if not chunk:
            return None
        header += chunk
    size = struct.unpack(">I", header)[0]
    body = b""
    while len(body) < size:
        chunk = conn.recv(size - len(body))
        if not chunk:
            return None
        body += chunk
    return json.loads(body)


class FakeDaemon:
    def __init__(self, respond):
        self.dir = tempfile.mkdtemp(prefix="avfd")
        self.path = os.path.join(self.dir, "s")
        self.respond = respond
        self.requests = []
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(self.path)
        self.sock.listen(4)
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                request = read_request(conn)
                self.requests.append(request)
                payload = self.respond(request) if request else None
                if payload is not None:
                    conn.sendall(payload)

    def close(self):
        self.sock.close()
        shutil.rmtree(self.dir, ignore_errors=True)


def discovery(native_repo, **fields) -> Path:
    path = daemon_common.launcher_discovery_file(_info()["exe"], str(native_repo))
    path.parent.mkdir(parents=True, exist_ok=True)
    base = {"protocol": 1, "cli_version": _info()["version"]}
    base.update(fields)
    path.write_text(json.dumps(base) if isinstance(base, dict) else base, encoding="utf-8")
    return path


# Each fallback runs Python, which would otherwise start a real daemon that overwrites the test's discovery file.
NO_SPAWN = {"AV_DAEMON": "0"}


def run(native_repo, *args, env=None, cwd=None, launcher=None):
    return subprocess.run([launcher or LAUNCHER, *args], cwd=str(cwd or native_repo), capture_output=True, text=True,
                          env={**(env or _clean_env()), **NO_SPAWN}, timeout=30)


def key_file(tmp_path, token="secret-token\n") -> str:
    path = tmp_path / "daemon.key"
    path.write_text(token)
    return str(path)


def test_value_form_global_options_and_flag_only_argv_are_classified(native_repo):
    assert "fallback: no_discovery_file" in run(native_repo, "--output=json", "status").stderr
    assert "fallback: not_eligible" in run(native_repo, "--output", "json").stderr


def test_outside_a_repository_the_launcher_falls_back(tmp_path):
    bare = tmp_path / "bare"
    bare.mkdir()
    assert "fallback: not_a_repo" in run(bare, "status", cwd=bare).stderr


def test_home_less_environments_use_the_working_directory(native_repo):
    env = {k: v for k, v in _clean_env().items() if k not in ("HOME", "XDG_RUNTIME_DIR")}
    assert "fallback: no_discovery_file" in run(native_repo, "status", env=env).stderr


@pytest.mark.parametrize("content,reason", [
    ("{not json", "malformed_discovery_file"),
    (json.dumps({"protocol": 2, "cli_version": "x"}), "version_skew"),
    (json.dumps({"protocol": 1, "cli_version": "other"}), "version_skew"),
])
def test_unusable_discovery_files_name_their_reason(native_repo, content, reason):
    path = daemon_common.launcher_discovery_file(_info()["exe"], str(native_repo))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    assert f"fallback: {reason}" in run(native_repo, "status").stderr


def test_discovery_without_endpoint_or_token_file(native_repo, tmp_path):
    discovery(native_repo, endpoint="", key_path="")
    assert "fallback: malformed_discovery_file" in run(native_repo, "status").stderr
    discovery(native_repo, endpoint=str(tmp_path / "s"), key_path=str(tmp_path / "missing.key"))
    assert "fallback: no_token" in run(native_repo, "status").stderr


def test_dead_and_oversized_endpoints_are_unreachable(native_repo, tmp_path):
    key = key_file(tmp_path)
    discovery(native_repo, endpoint=str(tmp_path / "nobody-listens"), key_path=key)
    assert "connect() failed immediately" in run(native_repo, "status").stderr
    discovery(native_repo, endpoint="/" + "x" * 300, key_path=key)
    out = run(native_repo, "status").stderr
    assert "socket path too long" in out and "fallback: unreachable" in out


def test_a_daemon_that_hangs_up_or_sends_garbage_is_unreachable(native_repo, tmp_path):
    key = key_file(tmp_path)
    for payload in (lambda req: None, lambda req: struct.pack(">I", 9 * 1024 * 1024),
                    lambda req: struct.pack(">I", 5) + b"{oops"):
        fake = FakeDaemon(payload)
        try:
            discovery(native_repo, endpoint=fake.path, key_path=key)
            assert "fallback: unreachable" in run(native_repo, "status").stderr
            assert fake.requests and fake.requests[0]["argv"] == ["status"]
        finally:
            fake.close()


def test_error_frames_and_forged_macs_fall_back_with_their_reason(native_repo, tmp_path):
    key = key_file(tmp_path)
    for payload, reason in ((lambda req: frame({"error": "busy"}), "busy"),
                            (lambda req: frame({"server_nonce_mac": "0" * 64, "stdout": "", "stderr": "", "exit_code": 0}), "auth_failed")):
        fake = FakeDaemon(payload)
        try:
            discovery(native_repo, endpoint=fake.path, key_path=key)
            assert f"fallback: {reason}" in run(native_repo, "status").stderr
        finally:
            fake.close()


@pytest.mark.parametrize("token", ["short\n", "t" * 100 + "\r\n"])
def test_a_correctly_signed_reply_is_printed_verbatim(native_repo, tmp_path, token):
    key = key_file(tmp_path, token)

    def reply(req):
        mac = hmac.new(token.rstrip("\r\n ").encode(), req["nonce"].encode(), hashlib.sha256).hexdigest()
        return frame({"server_nonce_mac": mac, "stdout": "served by fake\n", "stderr": "", "exit_code": 3})

    fake = FakeDaemon(reply)
    try:
        discovery(native_repo, endpoint=fake.path, key_path=key)
        result = run(native_repo, "status")
        assert result.returncode == 3 and "served by fake" in result.stdout
        assert "direct daemon round trip succeeded" in result.stderr
    finally:
        fake.close()


def test_python_is_found_next_to_the_launcher_or_on_path(native_repo, tmp_path):
    env = _clean_env({"AV_NO_DAEMON": "1", "PYTHONPATH": os.pathsep.join(filter(None, [str(Path(__file__).resolve().parent.parent / "python"), os.environ.get("PYTHONPATH", "")]))})
    beside = tmp_path / "beside"
    beside.mkdir()
    shutil.copy(LAUNCHER, beside / "av")
    (beside / "python3").symlink_to(sys.executable)
    assert run(native_repo, "--help", launcher=str(beside / "av"), env=env).returncode == 0
    alone = tmp_path / "alone"
    alone.mkdir()
    shutil.copy(LAUNCHER, alone / "av")
    path_env = {**env, "PATH": f"{Path(sys.executable).parent}{os.pathsep}{env.get('PATH', '')}"}
    assert run(native_repo, "--help", launcher=str(alone / "av"), env=path_env).returncode == 0


def test_an_unrunnable_python_override_is_reported(native_repo, tmp_path):
    fake = tmp_path / "not-executable"
    fake.write_text("x")
    fake.chmod(0o644)
    result = run(native_repo, "--help", env=_clean_env({"AV_NO_DAEMON": "1", "AV_PYTHON": str(fake)}))
    assert result.returncode == 1 and "could not find a Python interpreter" in result.stderr


def test_a_commit_carries_an_intent_id_and_a_fallback_inherits_it(native_repo, tmp_path):
    key = key_file(tmp_path)
    fake = FakeDaemon(lambda req: None)  # hangs up: the reply is lost after the request was sent
    seen = tmp_path / "intent-seen"
    python = tmp_path / "fake-python"
    python.write_text(f'#!/bin/sh\nprintf "%s" "$AV_COMMIT_INTENT" > "{seen}"\n')
    python.chmod(0o755)
    try:
        discovery(native_repo, endpoint=fake.path, key_path=key)
        run(native_repo, "commit", "-m", "x", env=_clean_env({"AV_PYTHON": str(python)}))
        intent = fake.requests[0]["intent_id"]
        assert len(intent) == 32 and set(intent) <= set("0123456789abcdef")
        assert seen.read_text() == intent
        run(native_repo, "status", env=_clean_env({"AV_PYTHON": str(python)}))
        assert "intent_id" not in fake.requests[1]
    finally:
        fake.close()
