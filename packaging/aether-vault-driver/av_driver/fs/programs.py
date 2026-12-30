"""Which program holds a file of a mount open, for messages that ask the user to close it."""
from __future__ import annotations

import ctypes
import functools
import sys
from pathlib import Path
from typing import Any

QUERY_LIMITED = 0x1000  # PROCESS_QUERY_LIMITED_INFORMATION
# Programs that look into files nobody asked them to: previews, the search index, the antivirus scan.
SCANNERS = frozenset({"explorer.exe", "msmpeng.exe", "searchindexer.exe", "searchprotocolhost.exe", "searchfilterhost.exe",
                      "prevhost.exe", "dllhost.exe"})
PREVIEW_LIMIT = 64 << 20  # above this size, a scanner's reads never start fetching ahead


def is_scanner(pid: int) -> bool:
    return executable(pid).lower() in SCANNERS


def name_of(pid: int) -> str:
    """`editor.exe (pid 41)`; only the number where the system will not say."""
    name = executable(pid)
    return f"{name} (pid {pid})" if name else f"pid {pid}"


def _mac_name(pid: int) -> str:
    """macOS has no /proc: the system library's `proc_name` gives the name."""
    library = ctypes.CDLL("libproc.dylib", use_errno=True)
    text = ctypes.create_string_buffer(256)
    return text.value.decode("utf-8", "replace") if library.proc_name(pid, text, len(text)) > 0 else ""


@functools.lru_cache(maxsize=1)
def _kernel32() -> Any:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined,unused-ignore]
    kernel.OpenProcess.restype = ctypes.c_void_p
    return kernel


def executable(pid: int) -> str:
    """The file name of the program, or nothing where the system will not say."""
    name = ""
    try:
        if sys.platform == "win32":
            kernel = _kernel32()
            process = kernel.OpenProcess(QUERY_LIMITED, False, pid)
            if process:
                text, size = ctypes.create_unicode_buffer(1024), ctypes.c_uint32(1024)
                if kernel.QueryFullProcessImageNameW(ctypes.c_void_p(process), 0, text, ctypes.byref(size)):
                    name = text.value.rpartition("\\")[2]
                kernel.CloseHandle(ctypes.c_void_p(process))
        elif sys.platform == "darwin":
            name = _mac_name(int(pid))
        else:
            name = Path(f"/proc/{int(pid)}/comm").read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        pass
    return name
