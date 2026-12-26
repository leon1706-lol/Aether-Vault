"""The optional Linux module `avfs_lite` (packaged apart, GPL-2.0, in `packaging/aether-vault-kmod`): finished, verified
files are read by the kernel straight from their local copy. Everything works without it. The interface is its
`avfs_uapi.h`, version 1."""
from __future__ import annotations

import ctypes
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any

from av_driver.errors import DriverError
from av_driver.rules import kernelpath

FILESYSTEM = "avfs_lite"
PACKAGE = "aether-vault-avfs-lite"
VERSION = "1.0.0"
ABI = 1
ADD_VERITY = 1
_ADD = struct.Struct("=IIiIQQq")  # struct avfs_add


def _ioc(direction: int, number: int, size: int) -> int:
    return (direction << 30) | (size << 16) | (0xA7 << 8) | number


IOC_VERSION, IOC_ADD, IOC_SEAL = _ioc(2, 1, 4), _ioc(1, 2, _ADD.size), _ioc(0, 3, 0)


def loaded(filesystems: str = "/proc/filesystems") -> bool:
    try:
        return any(line.split()[-1:] == [FILESYSTEM] for line in Path(filesystems).read_text().splitlines())
    except OSError:
        return False


def status() -> dict[str, Any]:
    if not sys.platform.startswith("linux"):
        note = ("the Windows kernel driver is not released: it has no signature yet" if sys.platform == "win32"
                else "macOS has no kernel extension; the folder is served by macFUSE or FUSE-T")
        return {"available": False, "loaded": False, "installed": False, "note": note}
    release = os.uname().release
    installed = Path(f"/usr/src/{PACKAGE}-{VERSION}").is_dir()
    return {"available": True, "loaded": loaded(), "installed": installed, "kernel": release, "abi": ABI,
            "headers": Path(f"/lib/modules/{release}/build").is_dir(), "dkms": shutil.which("dkms") is not None,
            "note": "" if loaded() else "not loaded: every mount works without it"}


def source_folder(given: str | None = None) -> Path:
    """The module's source: the folder named, or the one of this source checkout. The Python package does not carry it."""
    found = Path(given) if given else Path(__file__).resolve().parents[2] / "aether-vault-kmod"
    if not (found / "dkms.conf").is_file():
        raise DriverError("validation", "the module's source is not here: download aether-vault-kmod from the project's "
                          "repository and pass --source DIR")
    return found


def install_steps(source: Path) -> list[list[str]]:
    target = f"/usr/src/{PACKAGE}-{VERSION}"
    return [["cp", "-r", str(source / "src"), str(source / "dkms.conf"), str(source / "Makefile"), target],
            ["dkms", "install", f"{PACKAGE}/{VERSION}"], ["modprobe", FILESYSTEM]]


def remove_steps() -> list[list[str]]:
    return [["modprobe", "-r", FILESYSTEM], ["dkms", "remove", f"{PACKAGE}/{VERSION}", "--all"],
            ["rm", "-rf", f"/usr/src/{PACKAGE}-{VERSION}"]]


def run_steps(steps: list[list[str]]) -> None:
    for command in steps:
        if command[0] == "cp":
            Path(command[-1]).mkdir(parents=True, exist_ok=True)
        done = subprocess.run(command, capture_output=True, text=True, check=False)
        if done.returncode != 0 and command[:2] != ["modprobe", "-r"]:
            raise DriverError("mount_failed", f"{' '.join(command)} failed: {done.stderr.strip() or done.returncode}")


# -- the interface --------------------------------------------------------------------------------------------------


def _libc() -> Any:
    return ctypes.CDLL(None, use_errno=True)


def _checked(result: int, what: str) -> int:
    if result < 0:
        number = ctypes.get_errno()
        raise DriverError("mount_failed", f"{what}: {os.strerror(number)}")
    return result


def _uid() -> int:
    return int(getattr(os, "getuid", lambda: 0)())


def mount(point: str, libc: Any = None, *, shared: bool = False) -> None:
    """Readable by this user only, unless `shared` (containers that run as other users)."""
    libc = libc or _libc()
    options = f"uid={_uid()}" + (",shared" if shared else "")
    _checked(libc.mount(b"none", os.fsencode(point), FILESYSTEM.encode(), 0, options.encode()),
             f"mounting {FILESYSTEM} at {point}")


def unmount(point: str, libc: Any = None) -> None:
    libc = libc or _libc()
    if libc.umount2(os.fsencode(point), 0) != 0:
        _checked(libc.umount2(os.fsencode(point), 2), f"unmounting {point}")  # files still open: detach, they keep reading


def seal_file(path: str) -> bool:
    """Asks the file system to keep the copy unchangeable itself (fs-verity). False where it cannot."""
    import errno
    import fcntl

    enable = struct.pack("=IIIIQIIQ11Q", 1, 1, 4096, 0, 0, 0, 0, 0, *([0] * 11))  # struct fsverity_enable_arg, SHA-256
    handle = os.open(path, os.O_RDONLY)
    try:
        fcntl.ioctl(handle, 0x40806685, enable)  # type: ignore[attr-defined,unused-ignore]  # FS_IOC_ENABLE_VERITY
    except OSError as error:
        return error.errno == errno.EEXIST
    finally:
        os.close(handle)
    return True


def measure_file(path: str) -> bytes | None:
    """The kernel's own digest of a sealed file, or None when it is not sealed or the file system cannot say."""
    try:
        import fcntl

        handle = os.open(path, os.O_RDONLY)
    except (ImportError, OSError):
        return None
    buffer = bytearray(struct.pack("=HH64x", 0, 64))  # struct fsverity_digest: algorithm, size of the room, digest
    try:
        fcntl.ioctl(handle, 0xC0046686, buffer)  # type: ignore[attr-defined,unused-ignore]  # FS_IOC_MEASURE_VERITY
    except OSError:
        return None
    finally:
        os.close(handle)
    size = struct.unpack_from("=H", buffer, 2)[0]  # pragma: no cover - needs a file system with fs-verity
    return bytes(buffer[:4 + min(size, 64)])  # pragma: no cover - needs a file system with fs-verity


def add(folder_fd: int, path: str, copy: str, size: int, mtime: float, *, verity: bool = False) -> None:
    """Hands one finished, verified copy to the mounted tree under `path`."""
    import fcntl

    if not kernelpath.path_accepted(path.split("/")):
        raise DriverError("mount_failed", f"the kernel path cannot show the name {path!r}")
    name = ctypes.create_string_buffer(path.encode("utf-8"))
    backing = os.open(copy, os.O_RDONLY)
    try:
        record = _ADD.pack(ABI, ADD_VERITY if verity else 0, backing, len(name.raw) - 1, ctypes.addressof(name), size,
                           int(mtime))
        fcntl.ioctl(folder_fd, IOC_ADD, record)  # type: ignore[attr-defined,unused-ignore]
    except OSError as error:
        raise DriverError("mount_failed", f"the kernel refused {path!r}: {error.strerror}") from error
    finally:
        os.close(backing)


def seal(folder_fd: int) -> None:
    import fcntl

    fcntl.ioctl(folder_fd, IOC_SEAL)  # type: ignore[attr-defined,unused-ignore]
