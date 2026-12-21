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
