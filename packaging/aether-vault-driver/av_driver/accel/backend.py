"""One interface for NVIDIA (CUDA), AMD (HIP) and a stand-in that keeps "device memory" in ordinary memory, so that the whole
pipeline can be tested on a machine without a card."""
from __future__ import annotations

import threading
import warnings
from dataclasses import dataclass
from typing import Any, NoReturn

from av_driver.accel import twins
from av_driver.errors import DriverError

Arg = tuple[str, Any]  # ("p", device address) | ("u64", n) | ("u32", n) | ("f32", x)
THREADS = 256
# items per launch, so that no launch runs long on a card that also draws the screen
PER_LAUNCH = {"av_sha256_blocks": 4096, "av_ungroup": 16 << 20, "av_convert": 4 << 20, "av_normalize": 4 << 20, "av_compare": 16 << 20}


@dataclass(frozen=True)
class Device:
    index: int
    name: str
    total_bytes: int
    free_bytes: int
    kind: str  # "cuda", "hip" or "standin"


class Session:
    """One device, used from one program. Addresses are integers; host buffers for copies come from `pinned`."""

    device: Device

    def _missing(self, what: str) -> NoReturn:
        raise DriverError("driver_required", f"the {self.device.kind} backend has no {what}")

    def pci_bus(self) -> str:
        return ""

    def alloc(self, size: int) -> int:
        self._missing("alloc")

    def free(self, address: int) -> None:
        self._missing("free")

    def pinned(self, size: int) -> tuple[Any, memoryview]:
        """(handle, writable view) of page-locked host memory, which the card copies from at full speed."""
        self._missing("pinned")

    def unpin(self, handle: Any) -> None:
        self._missing("unpin")

    def stream(self) -> Any:
        self._missing("stream")

    def lanes(self, count: int) -> list[Any]:
        """`count` streams that live as long as the session: a new stream per load would stay on the card."""
        lanes = self.__dict__.setdefault("_lanes", [])
        while len(lanes) < count:
            lanes.append(self.stream())
        return list(lanes[:count])

    def copy_in(self, address: int, source: memoryview, stream: Any) -> Any:
        """Starts a copy to the card and returns the event that says it is done."""
        self._missing("copy_in")

    def wait(self, event: Any) -> None:
        self._missing("wait")

    def copy_out(self, address: int, size: int) -> bytes:
        self._missing("copy_out")

    def launch(self, name: str, args: list[Arg], items: int, stream: Any = None) -> None:
        """Runs a kernel over `items` work items and waits for it."""
        self._missing("launch")

    def run(self, name: str, args: list[Arg], items: int) -> None:
        """A kernel, or its processor twin when the card cannot run it: missing or failing kernels never fail the work."""
        try:
            self.launch(name, args, items)
        except DriverError as error:
            if error.reason != "driver_required":
                raise
            warnings.warn(f"the {name} kernel cannot run on this card; the processor does it ({error})", stacklevel=2)
            twins.run(name, _Through(self), args)

    def write(self, address: int, data: bytes) -> None:
        if data:
            handle, view = self.pinned(len(data))
            try:
                view[:len(data)] = data
                self.wait(self.copy_in(address, view[:len(data)], self.lanes(1)[0]))
            finally:
                view.release()
                self.unpin(handle)

    def export(self, address: int) -> bytes:
        """A handle another process of this user can open the allocation with."""
        self._missing("export")

    def open_exported(self, handle: bytes) -> int:
        self._missing("open_exported")

    def close_exported(self, address: int) -> None:
        self._missing("close_exported")

    def sync(self) -> None:
        self._missing("sync")

    def free_bytes(self) -> int:
        self._missing("free_bytes")

    def close(self) -> None:
        self._missing("close")


class _Through:
    """A card's memory seen from the processor, for the twins."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def read(self, address: int, size: int) -> bytes:
        return self.session.copy_out(address, size)

    def write(self, address: int, data: bytes) -> None:
        self.session.write(address, data)


class StandinMemory:
    def __init__(self) -> None:
        self.blocks: dict[int, bytearray] = {}
        self._next = 1
        self._lock = threading.Lock()

    def add(self, size: int) -> int:
        with self._lock:
            base = self._next << 40
            self._next += 1
            self.blocks[base] = bytearray(size)
            return base

    def _find(self, address: int, size: int) -> tuple[bytearray, int]:
        base, offset = address >> 40 << 40, address & ((1 << 40) - 1)
        block = self.blocks.get(base)
        if block is None or offset + size > len(block):
            raise DriverError("integrity_failed", "a copy would have left its buffer")
        return block, offset

    def read(self, address: int, size: int) -> bytes:
        block, offset = self._find(address, size)
        return bytes(block[offset:offset + size])

    def write(self, address: int, data: bytes | memoryview) -> None:
        block, offset = self._find(address, len(data))
        block[offset:offset + len(data)] = data


class StandinSession(Session):
    def __init__(self, total_bytes: int = 1 << 30) -> None:
        self.memory = StandinMemory()
        self.total = total_bytes
        self.device = Device(0, "stand-in", total_bytes, total_bytes, "standin")
        self.launches: list[str] = []

    def alloc(self, size: int) -> int:
        if size > self.free_bytes():
            raise DriverError("disk_full", "out of device memory")
        return self.memory.add(size)

    def free(self, address: int) -> None:
        self.memory.blocks.pop(address, None)

    def pinned(self, size: int) -> tuple[Any, memoryview]:
        buffer = bytearray(size)
        return buffer, memoryview(buffer)

    def unpin(self, handle: Any) -> None:
        pass

    def stream(self) -> Any:
        return None

    def copy_in(self, address: int, source: memoryview, stream: Any) -> Any:
        self.memory.write(address, source)
        return None

    def wait(self, event: Any) -> None:
        pass

    def copy_out(self, address: int, size: int) -> bytes:
        return self.memory.read(address, size)

    def export(self, address: int) -> bytes:
        return address.to_bytes(64, "little")

    def open_exported(self, handle: bytes) -> int:
        return int.from_bytes(handle, "little")

    def close_exported(self, address: int) -> None:
        pass

    def launch(self, name: str, args: list[Arg], items: int, stream: Any = None) -> None:
        self.launches.append(name)
        twins.run(name, self.memory, args)

    def sync(self) -> None:
        pass

    def free_bytes(self) -> int:
        return self.total - sum(len(b) for b in self.memory.blocks.values())

    def close(self) -> None:
        self.memory.blocks.clear()


def grids(name: str, items: int) -> list[tuple[int, int]]:
    """(first item, number of thread blocks) of each launch of a kernel over `items`."""
    step = PER_LAUNCH.get(name, 1 << 20)
    return [(first, -(-min(step, items - first) // THREADS)) for first in range(0, items, step)]
