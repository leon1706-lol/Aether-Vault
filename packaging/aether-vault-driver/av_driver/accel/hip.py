"""AMD through the HIP runtime (`amdhip64`), loaded at run time. The calls mirror CUDA's, so the session is the CUDA one with
the names translated; the kernels are compiled on the machine with hipRTC from the same source and cached. Copying needs no
kernels, so a machine without hipRTC still loads models and does the rest on the processor."""
from __future__ import annotations

import ctypes
import hashlib
import os
import sys
from pathlib import Path
from typing import Any

from av_driver.accel import cuda
from av_driver.core.files import driver_home
from av_driver.errors import DriverError

NAMES = {
    "cuInit": "hipInit", "cuDeviceGetPCIBusId": "hipDeviceGetPCIBusId", "cuDeviceGetCount": "hipGetDeviceCount", "cuDeviceGet": "hipDeviceGet",
    "cuDeviceGetName": "hipDeviceGetName", "cuDeviceTotalMem_v2": "hipDeviceTotalMem", "cuMemGetInfo_v2": "hipMemGetInfo",
    "cuMemAlloc_v2": "hipMalloc", "cuMemFree_v2": "hipFree", "cuMemHostAlloc": "hipHostMalloc", "cuMemFreeHost": "hipHostFree",
    "cuStreamCreate": "hipStreamCreateWithFlags", "cuMemcpyHtoDAsync_v2": "hipMemcpyHtoDAsync", "cuMemcpyDtoH_v2": "hipMemcpyDtoH",
    "cuEventCreate": "hipEventCreateWithFlags", "cuEventRecord": "hipEventRecord", "cuEventSynchronize": "hipEventSynchronize",
    "cuEventDestroy_v2": "hipEventDestroy", "cuModuleLoadData": "hipModuleLoadData", "cuModuleGetFunction": "hipModuleGetFunction",
    "cuLaunchKernel": "hipModuleLaunchKernel", "cuStreamSynchronize": "hipStreamSynchronize", "cuCtxSynchronize": "hipDeviceSynchronize",
    "cuCtxGetStreamPriorityRange": "hipDeviceGetStreamPriorityRange", "cuStreamCreateWithPriority": "hipStreamCreateWithPriority",
    "cuIpcGetMemHandle": "hipIpcGetMemHandle", "cuIpcOpenMemHandle_v2": "hipIpcOpenMemHandle",
    "cuIpcCloseMemHandle": "hipIpcCloseMemHandle", "cuStreamDestroy_v2": "hipStreamDestroy", "cuModuleUnload": "hipModuleUnload",
}
# HIP has no contexts to keep: these become "use this device" or nothing
CONTEXT_CALLS = ("cuDevicePrimaryCtxRetain", "cuCtxSetCurrent", "cuDevicePrimaryCtxRelease_v2")


def library_paths() -> list[str]:
    if sys.platform == "win32":
        system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
        return [str(system / f"amdhip64_{version}.dll") for version in (7, 6)]
    return ["libamdhip64.so", "libamdhip64.so.6", "libamdhip64.so.5"]


def compiler_paths() -> list[str]:
    """hipRTC: part of the HIP SDK. On Windows only from the SDK the user installed (`HIP_PATH`), never the current folder."""
    if sys.platform == "win32":
        sdk = os.environ.get("HIP_PATH")
        return sorted(str(p) for p in Path(sdk, "bin").glob("hiprtc*.dll") if "builtins" not in p.name) if sdk else []
    return ["libhiprtc.so", "libhiprtc.so.6", "libhiprtc.so.5"]


def _open(paths: list[str], what: str) -> Any:
    for path in paths:
        try:
            return ctypes.CDLL(path)
        except OSError:
            continue
    raise DriverError("driver_required", f"no {what} on this machine")


class HipLibrary(cuda.Library):
    def __init__(self, paths: list[str] | None = None) -> None:
        self.dll = _open(paths or library_paths(), "AMD HIP runtime")
        self.index = 0
        self.check("cuInit", ctypes.c_uint(0))

    def check(self, name: str, *args: Any) -> None:
        if name in CONTEXT_CALLS:
            if name != "cuCtxSetCurrent":
                return
            name, args = "hipSetDevice", (ctypes.c_int(self.index),)
        real = NAMES.get(name, name)
        code = getattr(self.dll, real)(*args)
        if code:
            self.dll.hipGetErrorName.restype = ctypes.c_char_p
            text = self.dll.hipGetErrorName(code) or b"error"
            raise DriverError("disk_full" if code == 2 else "driver_required", f"{real} failed: {text.decode()} ({code})")


def compile_kernels(source: bytes, paths: list[str] | None = None) -> bytes:
    rtc = _open(paths if paths is not None else compiler_paths(), "hipRTC compiler")

    def check(name: str, *args: Any) -> None:
        if getattr(rtc, name)(*args):
            raise DriverError("driver_required", f"{name} failed: the kernels cannot be compiled for this card")

    program = ctypes.c_void_p()
    check("hiprtcCreateProgram", ctypes.byref(program), ctypes.c_char_p(source), b"av_kernels.cu", 0, None, None)
    try:
        check("hiprtcCompileProgram", program, 0, None)
        size = ctypes.c_size_t()
        check("hiprtcGetCodeSize", program, ctypes.byref(size))
        code = ctypes.create_string_buffer(size.value)
        check("hiprtcGetCode", program, code)
        return code.raw
    finally:
        rtc.hiprtcDestroyProgram(ctypes.byref(program))


def kernel_image(device_name: str, paths: list[str] | None = None) -> bytes:
    """The compiled kernels for this card, from the cache when its checksum still fits."""
    source = (cuda.HERE / "av_kernels.cu").read_bytes().replace(b"\r\n", b"\n")
    key = hashlib.sha256(source + b"\0" + device_name.encode()).hexdigest()[:32]
    cached = driver_home() / "kernels" / f"hip-{key}.bin"
    try:
        data = cached.read_bytes()
        if len(data) > 32 and hashlib.sha256(data[32:]).digest() == data[:32]:
            return data[32:]
    except FileNotFoundError:
        pass
    code = compile_kernels(source, paths)
    cached.parent.mkdir(parents=True, exist_ok=True)
    temporary = cached.with_suffix(f".{os.getpid()}.tmp")
    temporary.write_bytes(hashlib.sha256(code).digest() + code)
    os.replace(temporary, cached)
    return code


class HipSession(cuda.CudaSession):
    kind = "hip"

    def __init__(self, index: int = 0, library: HipLibrary | None = None) -> None:
        library = library or HipLibrary()
        library.index = index
        super().__init__(index, library)

    def _image(self) -> bytes:
        return kernel_image(self.device.name)
