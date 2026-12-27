"""AMD's direct storage access (`libhipfile`), loaded at run time. Declarations follow ROCm's `hipfile.h` 0.8, which AMD calls
an early preview; so do we."""
from __future__ import annotations

import ctypes
import os
from pathlib import Path
from typing import Any

from av_driver.errors import DriverError

LIBRARIES = ("libhipfile.so.0", "libhipfile.so")
OPAQUE_FD = 1


class _Error(ctypes.Structure):
    _fields_ = [("err", ctypes.c_int), ("hip_drv_err", ctypes.c_int)]


class _Handle(ctypes.Union):
    _fields_ = [("fd", ctypes.c_int), ("hFile", ctypes.c_void_p)]


class _Descr(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("handle", _Handle), ("fs_ops", ctypes.c_void_p)]


def load_library(names: tuple[str, ...] = LIBRARIES) -> Any:
    """The library with its calls declared, or None."""
    for name in names:
        try:
            library = ctypes.CDLL(name)
        except OSError:
            continue
        library.hipFileHandleRegister.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(_Descr)]
        library.hipFileHandleRegister.restype = _Error
        library.hipFileHandleDeregister.argtypes = [ctypes.c_void_p]
        library.hipFileHandleDeregister.restype = None
        library.hipFileRead.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_long, ctypes.c_long]
        library.hipFileRead.restype = ctypes.c_ssize_t
        return library
    return None


class HipFile:
    """One file opened for reading straight into graphics memory."""

    def __init__(self, path: str | Path, library: Any) -> None:
        self.path, self.library, self.handle = path, library, ctypes.c_void_p()
        self.direct = getattr(os, "O_DIRECT", 0)
        self._open()

    def _open(self) -> None:
        try:
            self.fd = os.open(self.path, os.O_RDONLY | self.direct)
        except OSError:  # a file system without direct access (tmpfs)
            self.direct = 0
            self.fd = os.open(self.path, os.O_RDONLY)
        descr = _Descr(OPAQUE_FD, _Handle(fd=self.fd), None)
        result = self.library.hipFileHandleRegister(ctypes.byref(self.handle), ctypes.byref(descr))
        if result.err:
            os.close(self.fd)
            raise DriverError("validation", f"hipFile cannot open '{self.path}' (error {result.err}/{result.hip_drv_err})")

    def read(self, pointer: int, size: int, offset: int) -> None:
        """Fills `size` bytes of graphics memory at `pointer` from `offset` in the file."""
        done = 0
        while done < size:
            count = self.library.hipFileRead(self.handle, pointer, size - done, offset + done, done)
            if count == -1 and self.direct:  # tensors start at unaligned places, which direct access may refuse
                self.__exit__()
                self.direct = 0
                self._open()
                continue
            if count <= 0:
                why = "is shorter than its header says" if count == 0 else f"could not be read directly (error {count})"
                raise DriverError("integrity_failed" if count == 0 else "validation", f"'{self.path}' {why}")
            done += count

    def __enter__(self) -> "HipFile":
        return self

    def __exit__(self, *_: object) -> None:
        self.library.hipFileHandleDeregister(self.handle)
        os.close(self.fd)
