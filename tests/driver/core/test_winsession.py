"""The hidden window that hears of a Windows logoff or shutdown."""
import sys
import threading

import pytest

from av_driver.core import winsession

windows = pytest.mark.skipif(sys.platform != "win32", reason="Windows window messages")


@windows
def test_the_end_of_the_session_asks_the_runtime_to_stop():
    import ctypes

    asked, finished = threading.Event(), threading.Event()

    def ending():
        asked.set()
        finished.set()  # the runtime has unmounted

    session = winsession.watch(ending, finished)
    try:
        assert session is not None and session.window
        send = ctypes.WinDLL("user32").SendMessageW
        send.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        send.restype = ctypes.c_ssize_t
        assert send(session.window, winsession.WM_QUERYENDSESSION, 0, 0) == 1
        assert send(session.window, winsession.WM_ENDSESSION, 0, 0) == 0  # another program refused: nothing ends
        assert not asked.is_set()
        assert send(session.window, winsession.WM_ENDSESSION, 1, 0) == 0
        assert asked.is_set()
        assert send(session.window, 0x0400, 0, 0) == 0  # any other message is Windows' own business
    finally:
        session.close()
    assert not session.thread.is_alive()
    session.close()  # a second time is harmless


def test_other_systems_need_no_window(monkeypatch):
    monkeypatch.setattr(winsession.sys, "platform", "linux")
    assert winsession.watch(lambda: None, threading.Event()) is None


@windows
def test_a_real_runtime_leaves_tidily_when_the_session_ends(tmp_path, monkeypatch):
    import ctypes
    import time
    from ctypes import wintypes

    from av_driver import api
    from av_driver.core import runtime

    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path / "driver"))
    api.enable(["core", "io", "security", "cache"])
    runtime.ensure_runtime()
    try:
        pid = int(runtime.running()["pid"])
        user32 = ctypes.WinDLL("user32")
        found: list[int] = []
        each_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def each(window, _):
            owner, name = wintypes.DWORD(), ctypes.create_unicode_buffer(200)
            user32.GetWindowThreadProcessId(window, ctypes.byref(owner))
            user32.GetClassNameW(window, name, len(name))
            if owner.value == pid and name.value.startswith(winsession.CLASS_NAME):
                found.append(window)
            return True

        user32.EnumWindows(each_type(each), 0)
        assert found, "the runtime has no session window"
        send = user32.SendMessageW
        send.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        began = time.monotonic()
        send(found[0], winsession.WM_ENDSESSION, 1, 0)
        assert time.monotonic() - began < winsession.WAIT  # it answered because it had finished, not by giving up
        deadline = time.monotonic() + 10
        while runtime.pid_alive(pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not runtime.pid_alive(pid)
        assert "the session is ending" in (tmp_path / "driver" / "logs" / "driver.log").read_text(encoding="utf-8")
    finally:
        api.stop()
