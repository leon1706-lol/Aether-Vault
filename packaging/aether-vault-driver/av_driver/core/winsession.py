"""Windows tells a process without a window nothing at logoff or shutdown. A hidden window of the runtime's own is told, so
its mounts come down tidily instead of being cut off."""
from __future__ import annotations

import sys
import threading
from collections.abc import Callable

WM_DESTROY, WM_CLOSE, WM_QUERYENDSESSION, WM_ENDSESSION = 0x0002, 0x0010, 0x0011, 0x0016
CLASS_NAME = "AetherVaultDriverSession"
WAIT = 5.0  # Windows ends a process that takes longer than this to answer


class Session:
    """The hidden window and the thread that serves it. `ending` asks the runtime to stop; `finished` is set once it has."""

    def __init__(self, ending: Callable[[], None], finished: threading.Event) -> None:
        self.ending, self.finished = ending, finished
        self.window: int | None = None
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True, name="av-driver-session")
        self.thread.start()
        self.ready.wait(WAIT)

    def message(self, code: int, wparam: int) -> int | None:
        """The answer to one window message, or None for Windows' own handling."""
        if code == WM_QUERYENDSESSION:
            return 1  # yes, the session may end
        if code == WM_ENDSESSION:
            if wparam:
                self.ending()
                self.finished.wait(WAIT)
            return 0
        return None

    def _serve(self) -> None:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        procedure_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

        class WindowClass(ctypes.Structure):
            _fields_ = [("style", wintypes.UINT), ("procedure", procedure_type), ("class_extra", ctypes.c_int),
                        ("window_extra", ctypes.c_int), ("instance", wintypes.HINSTANCE), ("icon", wintypes.HICON),
                        ("cursor", wintypes.HANDLE), ("background", wintypes.HBRUSH), ("menu", wintypes.LPCWSTR),
                        ("name", wintypes.LPCWSTR)]

        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.DefWindowProcW.restype = ctypes.c_ssize_t
        user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int,
                                           ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                                           wintypes.HINSTANCE, wintypes.LPVOID]
        user32.CreateWindowExW.restype = wintypes.HWND
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        user32.RegisterClassW.argtypes = [ctypes.c_void_p]
        user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
        user32.GetMessageW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.UINT]
        user32.DispatchMessageW.argtypes = [ctypes.c_void_p]

        def procedure(window: int, code: int, wparam: int, lparam: int) -> int:
            if code == WM_CLOSE:
                user32.DestroyWindow(window)
                return 0
            if code == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            answer = self.message(code, wparam)
            return user32.DefWindowProcW(window, code, wparam, lparam) if answer is None else answer

        kept = procedure_type(procedure)
        instance = kernel32.GetModuleHandleW(None)
        name = f"{CLASS_NAME}-{id(self)}"
        described = WindowClass(procedure=kept, instance=instance, name=name)
        user32.RegisterClassW(ctypes.byref(described))
        try:
            self.window = user32.CreateWindowExW(0, name, name, 0, 0, 0, 0, 0, None, None, instance, None)
            self.ready.set()
            pending = wintypes.MSG()
            while self.window and user32.GetMessageW(ctypes.byref(pending), None, 0, 0) > 0:
                user32.DispatchMessageW(ctypes.byref(pending))
        finally:
            self.ready.set()
            user32.UnregisterClassW(name, instance)

    def close(self) -> None:
        if self.window:
            import ctypes

            ctypes.WinDLL("user32").PostMessageW(ctypes.c_void_p(self.window), WM_CLOSE, 0, 0)
        self.thread.join(timeout=WAIT)


def watch(ending: Callable[[], None], finished: threading.Event) -> Session | None:
    """A watched session on Windows; elsewhere nothing, where SIGTERM already says it."""
    return Session(ending, finished) if sys.platform == "win32" else None
