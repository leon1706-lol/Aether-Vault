"""Every request the runtime answers reaches the mount manager with its values."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from av_driver.core import runtime, state
from av_driver.errors import DriverError


class Recorder:
    def __init__(self):
        self.asked: list[tuple] = []

    def __getattr__(self, name):
        def call(*args, **kwargs):
            self.asked.append((name, args, kwargs))
            return {"did": name}

        return call


def test_requests_are_passed_on(monkeypatch):
    server = runtime.Runtime()
    server.manager = Recorder()
    methods = server.methods()
    params = {"target": "t", "message": "m", "into": "r", "file": "f", "number": 2}
    for name, method in methods.items():
        if name.split(".")[-1] in ("diff", "commit", "sync", "refresh", "adopt", "discard", "receipt", "restore", "restore_points",
                                   "why", "provenance", "hint", "unmount"):
            method.handler(params)
    assert {"diff", "commit", "discard", "restore_points", "why", "hint"} <= {name for name, _a, _k in server.manager.asked}
    monkeypatch.setattr(state, "load", lambda: {"modules": []})
    mount = next(m for n, m in methods.items() if n.split(".")[-1] == "mount")
    with pytest.raises(DriverError, match="fs module"):
        mount.handler({})


def test_a_busy_metrics_port_does_not_stop_the_start(monkeypatch, capsys):
    server = runtime.Runtime()
    closed: list[str] = []

    def busy():
        server.exporter = SimpleNamespace(shutdown=lambda: closed.append("shutdown"), server_close=lambda: closed.append("close"))
        raise DriverError("validation", "port in use")

    monkeypatch.setattr(server, "apply_metrics", busy)
    monkeypatch.setattr(state, "may_start", lambda: False)
    monkeypatch.setattr(runtime, "TICK", 0.01)
    monkeypatch.setattr(state, "may_start", iter([True, False, False]).__next__)
    assert server.run() == 0
    assert "port in use" in capsys.readouterr().err and closed == ["shutdown", "close"]
