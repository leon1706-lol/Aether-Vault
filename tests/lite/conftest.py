"""AV Lite tests. In a Main dev venv, Lite is simulated: `AV_CLIENT_EDITION=lite` for in-process calls, and for
subprocesses also an import blocker for every AV Main package."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from python.av_engine import editions
from python.av_cli.main import cli

#: For what only works with AV Main installed (the CI job `lite-install` has none of it).
needs_main = pytest.mark.skipif(importlib.util.find_spec("av_main") is None, reason="needs AV Main installed")

MAIN_PACKAGES = ("av_main", "fastapi", "starlette", "sqlalchemy", "uvicorn", "redis", "alembic", "asyncpg", "httpx")

# Runs `av` with AV Main's packages unimportable and, on request, every outgoing connection refused.
RUNNER = """
import socket, sys
BLOCKED = {blocked!r}
class Block:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in BLOCKED:
            raise ImportError("blocked: AV Lite has no " + name)
sys.meta_path.insert(0, Block())
if {no_network!r}:
    def refuse(*a, **k):
        raise AssertionError("AV Lite opened a network connection")
    socket.socket.connect = refuse
    socket.socket.connect_ex = refuse
from av_cli.main import run
sys.argv = ["av", *sys.argv[1:]]
try:
    run()
finally:
    loaded = sorted(m for m in sys.modules if m.split(".")[0] in BLOCKED)
    if loaded:
        raise SystemExit("loaded AV Main packages: " + ", ".join(loaded))
"""


@pytest.fixture(autouse=True)
def fresh_edition_cache():
    probe = editions.main_installed  # tests replace the attribute; the cache belongs to the original
    probe.cache_clear()
    yield
    probe.cache_clear()


@pytest.fixture(autouse=True)
def own_user_config(tmp_path_factory, monkeypatch):
    """The suite's isolated home is shared by the session; edition settings must not leak between tests."""
    from python.av_engine import fsutil

    monkeypatch.setattr(fsutil, "USER_CONFIG_DIR", tmp_path_factory.mktemp("user-config") / ".aether-vault")


@pytest.fixture
def lite(monkeypatch):
    monkeypatch.setenv(editions.ENV_VAR, "lite")
    monkeypatch.setenv("AV_NO_DAEMON", "1")


@pytest.fixture
def av():
    """In-process `av`, returning the click result; `av.json(...)` returns the envelope."""
    runner = CliRunner()

    def call(*args, code=0, **kwargs):
        result = runner.invoke(cli, list(args), **kwargs)
        assert result.exit_code == code, f"av {' '.join(args)} -> {result.exit_code}\n{result.output}\n{result.exception!r}"
        return result

    def as_json(*args, code=0):
        return json.loads(call("--output", "json", *args, code=code).stdout.strip().splitlines()[-1])

    call.json = as_json
    return call


@pytest.fixture
def repo(tmp_path, monkeypatch, lite, av):
    path = tmp_path / "project"
    path.mkdir()
    monkeypatch.chdir(path)
    av("init", "--yes")
    return path


def lite_process(cwd: Path, *args: str, no_network: bool = True, env: dict | None = None):
    """A real `av` process behaving like a Lite install."""
    merged = {**os.environ, editions.ENV_VAR: "lite", "AV_NO_DAEMON": "1", **(env or {})}
    return subprocess.run([sys.executable, "-c", RUNNER.format(blocked=MAIN_PACKAGES, no_network=no_network), *args],
                          cwd=cwd, env=merged, capture_output=True, encoding="utf-8", errors="replace", timeout=120)


@pytest.fixture(autouse=True)
def no_real_docker(tmp_path_factory, monkeypatch):
    """`av auth set-token` and friends write a `.env` beside the compose file and recreate the engine container:
    point them at an empty directory and report Docker as absent, so no test touches the real checkout or stack."""
    from python.av_cli import docker_runtime, main

    sandbox = tmp_path_factory.mktemp("compose")
    (sandbox / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    monkeypatch.setattr(main, "_find_source_root", lambda: sandbox)
    monkeypatch.setattr(docker_runtime, "check_docker_running",
                        lambda: docker_runtime.DockerCheckResult.NOT_RUNNING)
    monkeypatch.setattr(docker_runtime, "restart_service", lambda *a, **k: False)
