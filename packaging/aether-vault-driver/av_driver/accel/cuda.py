"""NVIDIA through the CUDA driver library alone (`nvcuda.dll` / `libcuda.so.1`): no toolkit, no PyTorch. The kernels are the
PTX in `kernels/`, checked against its recorded checksum before the graphics driver compiles it."""
from __future__ import annotations

import ctypes
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from av_driver.accel import backend
from av_driver.errors import DriverError

HERE = Path(__file__).resolve().parent / "kernels"
_PTR = ctypes.c_uint64


class _IpcHandle(ctypes.Structure):
    _fields_ = [("reserved", ctypes.c_ubyte * 64)]


def library_path() -> str:
    if sys.platform == "win32":  # only from the system folder, never from wherever the program happens to be
        import os

        return str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvcuda.dll")
    return "libcuda.so.1"


def ptx_source() -> bytes:
    """The committed PTX; refused when it is not the file that was built."""
    ptx = (HERE / "av_kernels.ptx").read_bytes().replace(b"\r\n", b"\n")
    recorded = json.loads((HERE / "checksums.json").read_text(encoding="utf-8"))["ptx_sha256"]
    if hashlib.sha256(ptx).hexdigest() != recorded:
        raise DriverError("integrity_failed", "av_kernels.ptx does not match its checksum: reinstall AV Driver")
    return ptx


class Library:
    """The driver library with the functions used here. A missing one disables only its feature."""

    def __init__(self, path: str | None = None) -> None:
        try:
            self.dll = ctypes.CDLL(path or library_path())
        except OSError as error:
            raise DriverError("driver_required", f"no NVIDIA driver library: {error}") from error
        self.check("cuInit", ctypes.c_uint(0))

    def check(self, name: str, *args: Any) -> None:
        function = getattr(self.dll, name)
        code = function(*args)
        if code:
            text = ctypes.c_char_p()
            self.dll.cuGetErrorName(code, ctypes.byref(text))
            reason = "disk_full" if code == 2 else "driver_required"  # 2 = out of memory
            raise DriverError(reason, f"{name} failed: {(text.value or b'error').decode()} ({code})")

    def devices(self) -> list[backend.Device]:
        count = ctypes.c_int()
        self.check("cuDeviceGetCount", ctypes.byref(count))
        found = []
        for index in range(count.value):
            device, name, total = ctypes.c_int(), ctypes.create_string_buffer(128), ctypes.c_size_t()
            self.check("cuDeviceGet", ctypes.byref(device), index)
            self.check("cuDeviceGetName", name, 128, device)
            self.check("cuDeviceTotalMem_v2", ctypes.byref(total), device)
            found.append(backend.Device(index, name.value.decode(), total.value, 0, "cuda"))
        return found


class CudaSession(backend.Session):
    kind = "cuda"

    """The device's primary context, the one PyTorch uses too, so addresses are shared with it."""

    def __init__(self, index: int = 0, library: Library | None = None) -> None:
        self.lib = library or Library()
        devices = self.lib.devices()
        if not 0 <= index < len(devices):
            raise DriverError("validation", f"there is no graphics card {index}")
        device = ctypes.c_int()
        self.lib.check("cuDeviceGet", ctypes.byref(device), index)
        self._device = device
        self.context = ctypes.c_void_p()
        self.lib.check("cuDevicePrimaryCtxRetain", ctypes.byref(self.context), device)
        self._use()
        self.device = backend.Device(index, devices[index].name, devices[index].total_bytes, self.free_bytes(), self.kind)
        self._module: ctypes.c_void_p | None = None
        self._streams: list[ctypes.c_void_p] = []
        self._events: list[ctypes.c_void_p] = []

    def _use(self) -> None:
        self.lib.check("cuCtxSetCurrent", self.context)

    def free_bytes(self) -> int:
        self._use()
        free, total = ctypes.c_size_t(), ctypes.c_size_t()
        self.lib.check("cuMemGetInfo_v2", ctypes.byref(free), ctypes.byref(total))
        return free.value

    def alloc(self, size: int) -> int:
        self._use()
        address = _PTR()
        self.lib.check("cuMemAlloc_v2", ctypes.byref(address), ctypes.c_size_t(max(1, size)))
        return address.value

    def free(self, address: int) -> None:
        self._use()
        self.lib.check("cuMemFree_v2", _PTR(address))

    def pinned(self, size: int) -> tuple[Any, memoryview]:
        self._use()
        host = ctypes.c_void_p()
        self.lib.check("cuMemHostAlloc", ctypes.byref(host), ctypes.c_size_t(size), ctypes.c_uint(0))
        view = memoryview((ctypes.c_ubyte * size).from_address(host.value or 0)).cast("B")
        return host, view

    def unpin(self, handle: Any) -> None:
        self._use()
        self.lib.check("cuMemFreeHost", handle)

    def stream(self) -> Any:
        self._use()
        stream = ctypes.c_void_p()
        try:  # the lowest priority the card offers: the user's own work on it goes first
            least, greatest = ctypes.c_int(), ctypes.c_int()
            self.lib.check("cuCtxGetStreamPriorityRange", ctypes.byref(least), ctypes.byref(greatest))
            self.lib.check("cuStreamCreateWithPriority", ctypes.byref(stream), ctypes.c_uint(0), least)
        except (DriverError, AttributeError):
            self.lib.check("cuStreamCreate", ctypes.byref(stream), ctypes.c_uint(0))
        self._streams.append(stream)
        return stream

    def export(self, address: int) -> bytes:
        self._use()
        handle = _IpcHandle()
        self.lib.check("cuIpcGetMemHandle", ctypes.byref(handle), _PTR(address))
        return bytes(handle.reserved)

    def open_exported(self, handle: bytes) -> int:
        self._use()
        address = _PTR()
        wrapped = _IpcHandle.from_buffer_copy(handle)
        self.lib.check("cuIpcOpenMemHandle_v2", ctypes.byref(address), wrapped, ctypes.c_uint(1))
        return address.value

    def close_exported(self, address: int) -> None:
        self._use()
        self.lib.check("cuIpcCloseMemHandle", _PTR(address))

    def pci_bus(self) -> str:
        """"0000:01:00.0", to find the processor cores next to the card; empty when the driver does not say."""
        text = ctypes.create_string_buffer(32)
        try:
            self.lib.check("cuDeviceGetPCIBusId", text, 32, self._device)
        except (DriverError, AttributeError):
            return ""
        return text.value.decode().lower()

    def copy_in(self, address: int, source: memoryview, stream: Any) -> Any:
        self._use()
        pointer = ctypes.addressof((ctypes.c_ubyte * len(source)).from_buffer(source))
        self.lib.check("cuMemcpyHtoDAsync_v2", _PTR(address), ctypes.c_void_p(pointer), ctypes.c_size_t(len(source)), stream)
        event = ctypes.c_void_p()
        self.lib.check("cuEventCreate", ctypes.byref(event), ctypes.c_uint(0))
        self.lib.check("cuEventRecord", event, stream)
        self._events.append(event)
        return event

    def wait(self, event: Any) -> None:
        self._use()
        self.lib.check("cuEventSynchronize", event)
        self.lib.check("cuEventDestroy_v2", event)
        self._events.remove(event)

    def copy_out(self, address: int, size: int) -> bytes:
        self._use()
        out = ctypes.create_string_buffer(size) if size else ctypes.create_string_buffer(1)
        if size:
            self.lib.check("cuMemcpyDtoH_v2", out, _PTR(address), ctypes.c_size_t(size))
        return out.raw[:size]

    def _image(self) -> bytes:
        """What the graphics driver is given to load: here the PTX text, which it compiles for this card."""
        return ptx_source() + b"\0"

    def _function(self, name: str) -> ctypes.c_void_p:
        if self._module is None:
            module = ctypes.c_void_p()
            self.lib.check("cuModuleLoadData", ctypes.byref(module), ctypes.c_char_p(self._image()))
            self._module = module
        function = ctypes.c_void_p()
        self.lib.check("cuModuleGetFunction", ctypes.byref(function), self._module, name.encode())
        return function

    def launch(self, name: str, args: list[backend.Arg], items: int, stream: Any = None) -> None:
        self._use()
        function = self._function(name)
        kinds = {"p": _PTR, "u64": ctypes.c_uint64, "u32": ctypes.c_uint32, "f32": ctypes.c_float}
        values: list[Any] = [kinds[kind](value) for kind, value in args]
        offset_arg = name != "av_sha256_blocks"  # its one launch covers every block
        launches = backend.grids(name, items) if offset_arg else [(0, -(-items // backend.THREADS))]
        for first, blocks in launches:
            launch_values = [*values, ctypes.c_uint64(first)] if offset_arg else values
            params = (ctypes.c_void_p * len(launch_values))(*[ctypes.cast(ctypes.byref(v), ctypes.c_void_p) for v in launch_values])
            self.lib.check("cuLaunchKernel", function, ctypes.c_uint(blocks), ctypes.c_uint(1), ctypes.c_uint(1),
                           ctypes.c_uint(backend.THREADS), ctypes.c_uint(1), ctypes.c_uint(1), ctypes.c_uint(0), stream, params, None)
            self.lib.check("cuStreamSynchronize", stream)

    def sync(self) -> None:
        self._use()
        self.lib.check("cuCtxSynchronize")

    def close(self) -> None:
        self._use()
        for event in self._events:
            self.lib.check("cuEventDestroy_v2", event)
        for stream in self._streams:
            self.lib.check("cuStreamDestroy_v2", stream)
        self._events, self._streams = [], []
        self.__dict__.pop("_lanes", None)
        if self._module is not None:
            self.lib.check("cuModuleUnload", self._module)
            self._module = None
        self.lib.check("cuDevicePrimaryCtxRelease_v2", self._device)
