"""A graphics driver library made of ordinary memory, with CUDA's or HIP's names and argument types. It lets the real library
bindings run on a machine without a card: addresses are real host addresses and kernels are the processor twins."""
from __future__ import annotations

import ctypes

from av_driver.accel import twins
from av_driver.accel.hip import NAMES

ARGS = {"av_sha256_blocks": "p u64 u64 u64 p", "av_ungroup": "p p u64 u32", "av_convert": "p p u64 u32 f32",
        "av_normalize": "p p u64 f32 f32", "av_compare": "p p u64 p"}
CTYPES = {"p": ctypes.c_uint64, "u64": ctypes.c_uint64, "u32": ctypes.c_uint32, "f32": ctypes.c_float}


class Memory:
    def read(self, address: int, size: int) -> bytes:
        return ctypes.string_at(address, size)

    def write(self, address: int, data: bytes) -> None:
        ctypes.memmove(address, bytes(data), len(data))


def value(argument: object) -> int:
    return argument.value if hasattr(argument, "value") else argument


class FakeDriver:
    def __init__(self, devices: int = 1, total: int = 1 << 30) -> None:
        self.count, self.total = devices, total
        self.blocks: dict[int, ctypes.Array] = {}
        self.pinned: dict[int, ctypes.Array] = {}
        self.fail: dict[str, int] = {}  # function -> error code
        self.calls: list[str] = []
        self.functions: list[str] = []
        self.images: list[bytes] = []
        self.live = {"stream": 0, "event": 0, "module": 0, "context": 0}
        self._handles = 0

    def __getattr__(self, name: str):
        real = {hip: cu for cu, hip in NAMES.items()}.get(name, name)
        method = getattr(type(self), f"_{real.removesuffix('_v2')}", None)
        if method is None:
            raise AttributeError(name)

        def call(*args):
            self.calls.append(name)
            code = self.fail.get(name, 0)
            return code if code else method(self, *args) or 0

        return call

    def _handle(self, out, kind: str) -> None:
        self._handles += 1
        self.live[kind] += 1
        out._obj.value = self._handles

    def _cuInit(self, flags):
        pass

    def _cuGetErrorName(self, code, out):
        out._obj.value = b"FAKE_ERROR"

    def _cuDeviceGetCount(self, out):
        out._obj.value = self.count

    def _cuDeviceGet(self, out, index):
        out._obj.value = value(index)

    def _cuDeviceGetName(self, out, size, device):
        out.value = b"Fake GPU"

    def _cuDeviceTotalMem(self, out, device):
        out._obj.value = self.total

    def _cuDevicePrimaryCtxRetain(self, out, device):
        self._handle(out, "context")

    def _cuDevicePrimaryCtxRelease(self, device):
        self.live["context"] -= 1

    def _cuCtxSetCurrent(self, context):
        pass

    def _hipSetDevice(self, index):
        pass

    def _cuMemGetInfo(self, free, total):
        free._obj.value = self.total - sum(len(b) for b in self.blocks.values())
        total._obj.value = self.total

    def _cuMemAlloc(self, out, size):
        if value(size) > self.total - sum(len(b) for b in self.blocks.values()):
            return 2
        block = (ctypes.c_ubyte * value(size))()
        self.blocks[ctypes.addressof(block)] = block
        out._obj.value = ctypes.addressof(block)

    def _cuMemFree(self, address):
        del self.blocks[value(address)]

    def _cuMemHostAlloc(self, out, size, flags):
        block = (ctypes.c_ubyte * value(size))()
        self.pinned[ctypes.addressof(block)] = block
        out._obj.value = ctypes.addressof(block)

    def _cuMemFreeHost(self, handle):
        del self.pinned[value(handle)]

    def _cuStreamCreate(self, out, flags):
        self._handle(out, "stream")

    def _cuCtxGetStreamPriorityRange(self, least, greatest):
        least._obj.value, greatest._obj.value = 1, -1

    def _cuStreamCreateWithPriority(self, out, flags, priority):
        assert value(priority) == 1
        self._handle(out, "stream")

    def _cuIpcGetMemHandle(self, out, address):
        out._obj.reserved[:8] = value(address).to_bytes(8, "little")

    def _cuIpcOpenMemHandle(self, out, handle, flags):
        out._obj.value = int.from_bytes(bytes(handle.reserved[:8]), "little")

    def _cuIpcCloseMemHandle(self, address):
        pass

    def _cuStreamDestroy(self, stream):
        self.live["stream"] -= 1

    def _cuStreamSynchronize(self, stream):
        pass

    def _cuCtxSynchronize(self):
        pass

    def _cuMemcpyHtoDAsync(self, target, source, size, stream):
        ctypes.memmove(value(target), source, value(size))

    def _cuMemcpyDtoH(self, target, source, size):
        ctypes.memmove(target, value(source), value(size))

    def _cuEventCreate(self, out, flags):
        self._handle(out, "event")

    def _cuEventRecord(self, event, stream):
        pass

    def _cuEventSynchronize(self, event):
        pass

    def _cuEventDestroy(self, event):
        self.live["event"] -= 1

    def _cuModuleLoadData(self, out, image):
        self.images.append(image.value)
        self._handle(out, "module")

    def _cuModuleUnload(self, module):
        self.live["module"] -= 1

    def _cuModuleGetFunction(self, out, module, name):
        self.functions.append(name.decode())
        out._obj.value = len(self.functions)

    def _cuLaunchKernel(self, function, blocks, by, bz, threads, ty, tz, shared, stream, params, extra):
        name = self.functions[function.value - 1]
        kinds = ARGS[name].split()
        values = [CTYPES[kind].from_address(params[i]).value for i, kind in enumerate(kinds)]
        if name == "av_sha256_blocks":
            assert blocks.value * threads.value >= values[3]
            first = 0
        else:
            first = ctypes.c_uint64.from_address(params[len(kinds)]).value
        if first == 0:  # the twins do the whole job at once
            twins.run(name, Memory(), [(kind, v) for kind, v in zip(kinds, values)])
