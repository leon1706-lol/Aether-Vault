"""Every Driver test works in its own AV_DRIVER_HOME, never in the user's folder."""
from __future__ import annotations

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
    from av_cli import cmd_repo, cmd_sync, core

    real = core._init_repo_structure

    def isolated(repo_root, extra_config=None):
        real(repo_root, {**(extra_config or {}), "remote_url": "http://127.0.0.1:9"})

    for module in (core, cmd_repo, cmd_sync):  # the commands bound the name at import
        monkeypatch.setattr(module, "_init_repo_structure", isolated)


@pytest.fixture(autouse=True)
def harmless_menu_key(monkeypatch):
    """File manager entries of the tests go to a registry key of their own."""
    from av_driver.core import explorer

    monkeypatch.setattr(explorer, "CLASSES", r"Software\AetherVaultTests\Classes")


@pytest.fixture(autouse=True)
def edition_known():
    """The edition is looked up once per process. Looked up here, before a test can hide packages, so the cache never keeps a
    test's answer for the next one."""
    from av_cli import editions

    editions.main_installed()
