"""The Windows login entry, against a registry key of its own."""
from __future__ import annotations

import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows registry")


@pytest.fixture
def key():
    import winreg

    handle = winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\AetherVaultTests\Run")
    yield handle
    winreg.CloseKey(handle)
    for name in ("Run", ""):
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, r"Software\AetherVaultTests" + (r"\Run" if name else ""))
        except OSError:
            pass


def test_the_run_entry_is_created_found_and_removed(key):
    import winreg

    from av_driver import api
    from av_driver.core import autostart

    assert autostart.is_enabled() is False and autostart.remove() is False
    where = autostart.enable()
    assert where.endswith(autostart.NAME) and autostart.is_enabled() is True
    value = winreg.QueryValueEx(key, autostart.NAME)[0]
    assert "av_driver.core.runtime" in value
    assert api.status()["login_entry"] is True
    assert autostart.remove() is True and autostart.is_enabled() is False
