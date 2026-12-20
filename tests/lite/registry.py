"""A real registry for the Lite sync tests: uvicorn on a free port against the test database (skips without it)."""
from __future__ import annotations

import importlib.util
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

import pytest

DATABASE_URL = os.environ.get("AV_TEST_DATABASE_URL",
                              "postgresql+asyncpg://av_user:av_password@localhost:5432/aether_vault_test")
REDIS_URL = os.environ.get("AV_TEST_REDIS_URL", "redis://localhost:6379/1")


def can_host() -> bool:
    """AV Main's server packages, Postgres and Redis. A real Lite install has none of the packages."""
    return importlib.util.find_spec("fastapi") is not None and _reachable(DATABASE_URL) and _reachable(REDIS_URL)


def _reachable(url: str) -> bool:
    parts = urlsplit(url)
    try:
        with socket.create_connection((parts.hostname, parts.port), timeout=1.5):
            return True
    except OSError:
        return False


class Registry:
    def __init__(self, workdir: Path, token: str = "", settings: dict | None = None):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.data_dir = workdir / "data"
        self.log_path = workdir / "registry.log"
        self.env = {**os.environ, "DATABASE_URL": DATABASE_URL, "REDIS_URL": REDIS_URL,
                    "AV_DATA_DIR": str(self.data_dir), "AV_API_TOKEN": token, "AV_VERIFY_COMMIT_HASH": "1",
                    "AV_DB_POOL_SIZE": "2", "AV_DB_MAX_OVERFLOW": "3",
                    "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "python")}
        self.env.pop("AV_APP_DATABASE_URL", None)
        self.env.update(settings or {})
        self.process: subprocess.Popen | None = None
        self.start()

    def start(self) -> None:
        log = open(self.log_path, "ab")
        self.process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "av_server.server:app", "--host", "127.0.0.1", "--port", str(self.port)],
            env=self.env, stdout=log, stderr=log)
        log.close()
        deadline = time.time() + 90
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"{self.url}/api/health", timeout=1):
                    return
            except OSError:
                if self.process.poll() is not None:
                    break
                time.sleep(0.2)
        self.stop()
        raise RuntimeError(self.log_path.read_text(errors="replace")[-3000:])

    def stop(self) -> None:
        if self.process and self.process.poll() is None:
            self.process.terminate()
            self.process.wait(timeout=30)

    def requests(self, needle: str) -> int:
        return sum(needle in line for line in self.log_path.read_text(errors="replace").splitlines())


@pytest.fixture(scope="session")
def make_registry():
    if not can_host():
        pytest.skip("needs AV Main's server packages, the test Postgres and Redis")
    started: list[Registry] = []

    def build(token: str = "", settings: dict | None = None) -> Registry:
        started.append(Registry(Path(tempfile.mkdtemp(prefix="av-lite-registry-")), token, settings))
        return started[-1]

    yield build
    for registry in started:
        registry.stop()


@pytest.fixture(scope="session")
def registry(make_registry):
    return make_registry()
