"""What kind of disk a folder is on, and how fast the graphics card's connection is. Anything that cannot be read is
"unknown" or left out; nothing here needs rights of an administrator."""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from pathlib import Path

IOCTL_STORAGE_QUERY_PROPERTY = 0x2D1400
SEEK_PENALTY = 7  # StorageDeviceSeekPenaltyProperty


def kind(path: Path, sys_root: Path = Path("/sys/dev/block")) -> str:
    """"ssd" (no seek penalty), "hdd" or "unknown" for the disk `path` is on."""
    try:
        existing = next(p for p in (path, *path.parents) if p.exists())
        if sys.platform == "win32":
            seeks = _windows_seek_penalty(os.path.splitdrive(os.path.abspath(existing))[0])
        else:
            device = existing.stat().st_dev
            node = (sys_root / f"{os.major(device)}:{os.minor(device)}").resolve()  # type: ignore[attr-defined,unused-ignore]
            queue = node / "queue" / "rotational"
            if not queue.is_file():  # a partition: the queue belongs to the disk above it
                queue = node.parent / "queue" / "rotational"
            seeks = queue.read_text().strip() == "1"
    except (OSError, StopIteration, AttributeError, ValueError):
        return "unknown"
    return "unknown" if seeks is None else "hdd" if seeks else "ssd"


def _windows_seek_penalty(drive: str) -> bool | None:  # pragma: no cover - the Windows call; only one system runs it
    if not drive.endswith(":"):
        return None  # a network share has no disk of its own
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined,unused-ignore]
    kernel.CreateFileW.restype = ctypes.c_void_p
    handle = kernel.CreateFileW("\\\\.\\" + drive, 0, 3, None, 3, 0, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        return None
    try:
        query = (ctypes.c_uint32 * 3)(SEEK_PENALTY, 0, 0)
        answer = (ctypes.c_ubyte * 12)()
        returned = ctypes.c_uint32()
        ok = kernel.DeviceIoControl(ctypes.c_void_p(handle), IOCTL_STORAGE_QUERY_PROPERTY, query, ctypes.sizeof(query),
                                    answer, ctypes.sizeof(answer), ctypes.byref(returned), None)
        return bool(answer[8]) if ok else None
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


def pcie_links(run=subprocess.run) -> list[str]:  # type: ignore[no-untyped-def]
    """"PCIe 4.0 x16" for every NVIDIA card: the most its place allows, not the power-saving rate of the moment."""
    command = ["nvidia-smi", "--query-gpu=pcie.link.gen.max,pcie.link.width.max", "--format=csv,noheader"]
    try:
        done = run(command, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return []
    links = []
    for line in done.stdout.splitlines() if done.returncode == 0 else []:
        generation, _, width = (part.strip() for part in line.partition(","))
        if generation.isdigit() and width.isdigit():
            links.append(f"PCIe {generation}.0 x{width}")
    return links
