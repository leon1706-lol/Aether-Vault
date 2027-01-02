"""Quiet mode against a real full-screen window. It covers the screen for a few seconds, so it only runs on request."""
from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest

from av_engine import quiet
from av_driver.core import runtime, state

pytestmark = pytest.mark.skipif(sys.platform != "win32" or os.environ.get("AV_DRIVER_LIVE_SCREEN") != "1",
                                reason="opens a full-screen window: set AV_DRIVER_LIVE_SCREEN=1 on Windows")
WINDOW = ("import tkinter; w = tkinter.Tk(); w.attributes('-fullscreen', True); w.attributes('-topmost', True);"
          "w.focus_force(); w.after(40000, w.destroy); w.mainloop()")


def wait_for(found, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found():
            return True
        time.sleep(0.25)
    return False


def test_a_full_screen_program_ends_an_unused_runtime(tmp_path, monkeypatch):
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path / "driver"))
    monkeypatch.setenv("AV_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AV_QUIET", raising=False)
    assert not quiet.active(), "something already asks for quiet, so this test could not show anything"
    state.enable()
    runtime.ensure_runtime()
    assert runtime.running() is not None
    window = subprocess.Popen([sys.executable, "-c", WINDOW])
    try:
        assert wait_for(quiet.active, 15), "Windows did not report the full-screen window"
        assert wait_for(lambda: runtime.running() is None, 30), "the unused runtime stayed"
    finally:
        window.kill()
        window.wait(10)
    assert quiet.active()  # it lasts a minute beyond the last trigger
    assert wait_for(lambda: not quiet.active(), 90)
