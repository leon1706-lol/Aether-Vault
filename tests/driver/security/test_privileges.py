"""Threat: something with fewer rights reaches what the user can do."""
from __future__ import annotations

import os
import sys
import time

import pytest

from av_driver.core import ipc

SECRET = b"s" * 32


def test_an_agent_cannot_call_what_is_not_offered_to_agents():
    stopped = []
    server = ipc.Server({"shutdown": ipc.Method(lambda p: stopped.append(p) or {}, 5, False)}, SECRET,
                        gate=lambda method, params, token: (lambda result: result))
    try:
        params = {ipc.AGENT_FIELD: "agent-token"}
        now = int(time.time())
        asked = {"method": "shutdown", "params": params, "nonce": 1, "ts": now,
                 "mac": ipc.sign_request(SECRET, "shutdown", params, 1, now)}
        answer = ipc._Connection(server, None)._answer(asked)
        assert not answer["ok"] and answer["error"]["reason"] == "access_denied" and not stopped
    finally:
        server.server_close()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows: the pipe's access list is covered by test_transport.py")
def test_the_endpoint_and_its_secret_are_the_users_alone(tmp_path, monkeypatch):
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path / "driver"))
    ipc.load_secret(create=True)
    folder = ipc.run_dir()
    assert os.stat(folder).st_mode & 0o077 == 0 and os.stat(folder / "secret").st_mode & 0o077 == 0
