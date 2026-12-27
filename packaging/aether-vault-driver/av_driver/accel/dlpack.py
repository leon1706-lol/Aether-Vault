"""A tensor on the card without PyTorch: an address, a type and a shape, exportable through DLPack to JAX, CuPy and others."""
from __future__ import annotations

import ctypes
from typing import Any

from av_driver.accel.backend import Session

# safetensors type -> (DLPack code, bits): 0 signed, 1 unsigned, 2 float, 4 bfloat, 6 bool
TYPES = {"BOOL": (6, 8), "U8": (1, 8), "I8": (0, 8), "I16": (0, 16), "U16": (1, 16), "F16": (2, 16), "BF16": (4, 16),
         "I32": (0, 32), "U32": (1, 32), "F32": (2, 32), "I64": (0, 64), "U64": (1, 64), "F64": (2, 64)}
DEVICE_TYPES = {"cuda": 2, "hip": 10, "standin": 1}


class _Device(ctypes.Structure):
    _fields_ = [("device_type", ctypes.c_int), ("device_id", ctypes.c_int)]


class _DataType(ctypes.Structure):
    _fields_ = [("code", ctypes.c_uint8), ("bits", ctypes.c_uint8), ("lanes", ctypes.c_uint16)]


class _Tensor(ctypes.Structure):
    _fields_ = [("data", ctypes.c_void_p), ("device", _Device), ("ndim", ctypes.c_int), ("dtype", _DataType),
                ("shape", ctypes.POINTER(ctypes.c_int64)), ("strides", ctypes.POINTER(ctypes.c_int64)), ("byte_offset", ctypes.c_uint64)]


class _Managed(ctypes.Structure):
    pass


_DELETER = ctypes.CFUNCTYPE(None, ctypes.c_void_p)
_Managed._fields_ = [("dl_tensor", _Tensor), ("manager_ctx", ctypes.c_void_p), ("deleter", _DELETER)]
_alive: dict[int, tuple[Any, ...]] = {}  # what a consumer still points at


def _delete(pointer: int) -> None:
    _alive.pop(pointer, None)


_delete_c = _DELETER(_delete)


class DeviceTensor:
    """Owns its memory: `free()` (or leaving the `with` block) returns it to the card."""

    def __init__(self, session: Session, address: int, dtype: str, shape: tuple[int, ...], size: int) -> None:
        self.session, self.address, self.dtype, self.shape, self.size = session, address, dtype, shape, size

    def tobytes(self) -> bytes:
        return self.session.copy_out(self.address, self.size)

    def free(self) -> None:
        if self.address:
            self.session.free(self.address)
            self.address = 0

    def __del__(self) -> None:
        try:
            self.free()
        except Exception:  # the session may already be closed
            pass

    def __enter__(self) -> "DeviceTensor":
        return self

    def __exit__(self, *_: object) -> None:
        self.free()

    def __dlpack_device__(self) -> tuple[int, int]:
        return DEVICE_TYPES[self.session.device.kind], self.session.device.index

    def __dlpack__(self, stream: Any = None, **_: Any) -> Any:
        code, bits = TYPES[self.dtype]
        shape = (ctypes.c_int64 * len(self.shape))(*self.shape)
        managed = _Managed()
        managed.dl_tensor = _Tensor(self.address, _Device(*self.__dlpack_device__()), len(self.shape), _DataType(code, bits, 1),
                                    shape, None, 0)
        managed.deleter = _delete_c
        pointer = ctypes.addressof(managed)
        _alive[pointer] = (managed, shape, self)
        new = ctypes.pythonapi.PyCapsule_New
        new.restype, new.argtypes = ctypes.py_object, [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p]
        return new(pointer, b"dltensor", None)
