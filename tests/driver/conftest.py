"""Every Driver test works in its own AV_DRIVER_HOME, never in the user's folder."""
from __future__ import annotations

import json
import os
import time

import pytest


@pytest.fixture(autouse=True)
def driver_home(tmp_path, monkeypatch):
    home = tmp_path / "driver-home"
    monkeypatch.setenv("AV_DRIVER_HOME", str(home))
    monkeypatch.delenv("AV_DRIVER", raising=False)
    return home


@pytest.fixture(autouse=True)
def harmless_run_key(monkeypatch):
    """The Windows login entry of the tests goes to a key of their own, never to the user's real Run key."""
    from av_driver.core import autostart

    monkeypatch.setattr(autostart, "RUN_KEY", r"Software\AetherVaultTests\Run")


@pytest.fixture(autouse=True)
def no_real_registry(monkeypatch):
    """A repository a Driver test initialises points at a closed port. `av init` would otherwise name localhost:8000, where the
    developer's own registry may be running, and a push from a test would land in it."""
    import importlib

    # the suite imports the CLI under two names, which are two sets of modules
    home = importlib.import_module("av_engine.repo")  # services call it through the engine's module
    real = home._init_repo_structure

    def isolated(repo_root, extra_config=None):
        real(repo_root, {**(extra_config or {}), "remote_url": "http://127.0.0.1:9"})

    # The commands bind the name at import, so all are imported before the first patch: one imported after it would
    # keep the patched function for the rest of the run. The engine's module is patched last, because `av_cli.core`
    # reads the name from it and must record the real function to put back.
    modules = [importlib.import_module(f"{root}.{name}") for root in ("av_cli", "python.av_cli")
               for name in ("core", "cmd_repo", "cmd_sync")]
    for module in [*modules, home]:
        monkeypatch.setattr(module, "_init_repo_structure", isolated)

@pytest.fixture(autouse=True)
def harmless_menu_key(monkeypatch):
    """File manager entries of the tests go to a registry key of their own."""
    from av_driver.core import explorer

    monkeypatch.setattr(explorer, "CLASSES", r"Software\AetherVaultTests\Classes")


@pytest.fixture
def traced(tmp_path, monkeypatch):
    """Records what the Driver does during the test and replays it against the proven models at the end."""
    from av_driver.core import trace

    record = tmp_path / "driver-trace"
    monkeypatch.setenv(trace.VARIABLE, str(record))
    yield record
    if record.is_file():
        broken = trace.check(record.read_text(encoding="utf-8").splitlines())
        assert not broken, broken[:5]


@pytest.fixture(autouse=True)
def edition_known():
    """The edition is looked up once per process. Looked up here, before a test can hide packages, so the cache never keeps a
    test's answer for the next one."""
    from av_engine import editions

    editions.main_installed()


@pytest.fixture(autouse=True)
def nothing_left_behind(driver_home):
    """After every Driver test: no runtime still alive, nothing still mounted, no half download."""
    from av_driver.core.runtime import pid_alive
    yield
    left = []
    endpoint = driver_home / "run" / "endpoint.json"
    if endpoint.exists():
        pid = int(json.loads(endpoint.read_text(encoding="utf-8")).get("pid", 0))
        end = time.time() + 10  # a runtime that was just told to stop may still be on its way out
        while pid not in (0, 1, os.getpid()) and pid_alive(pid) and time.time() < end:
            time.sleep(0.05)
        if pid not in (0, 1, os.getpid()) and pid_alive(pid):
            left.append(f"runtime {pid}")
    records = driver_home / "mounts.json"
    if records.exists():
        for record in json.loads(records.read_text(encoding="utf-8")).get("mounts", []):
            if os.path.ismount(record.get("path", "")):
                left.append(f"mount {record['path']}")
    partial = driver_home / "cache" / "partial"
    if partial.is_dir():
        left += [f"partial {path.name}" for path in partial.iterdir() if path.is_file()]
    assert not left, f"left behind: {left}"
