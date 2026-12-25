"""Which program holds a file of a mount open, for messages that ask the user to close it."""
from __future__ import annotations

import ctypes
import sys
from pathlib import Path

QUERY_LIMITED = 0x1000  # PROCESS_QUERY_LIMITED_INFORMATION


def name_of(pid: int) -> str:
    """`editor.exe (pid 41)`; only the number where the system will not say."""
    name = ""
    try:
        if sys.platform == "win32":
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined,unused-ignore]
            kernel.OpenProcess.restype = ctypes.c_void_p
            process = kernel.OpenProcess(QUERY_LIMITED, False, pid)
            if process:
                text, size = ctypes.create_unicode_buffer(1024), ctypes.c_uint32(1024)
                if kernel.QueryFullProcessImageNameW(ctypes.c_void_p(process), 0, text, ctypes.byref(size)):
                    name = text.value.rpartition("\\")[2]
                kernel.CloseHandle(ctypes.c_void_p(process))
        else:
            name = Path(f"/proc/{int(pid)}/comm").read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        pass
    return f"{name} (pid {pid})" if name else f"pid {pid}"
