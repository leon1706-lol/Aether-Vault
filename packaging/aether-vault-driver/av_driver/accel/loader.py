"""Models onto the card: `load_safetensors`, `load_into` and `DeviceLoader`. A file of a mounted version or a `Snapshot` is
verified before any of it is handed over; a plain local file is read as it is, like any loader would."""
from __future__ import annotations

import json
import queue
import struct
import os
import threading
import time
import warnings
from collections.abc import Callable, Iterable, Iterator, Sequence
from pathlib import Path
from typing import Any

from av_driver.core import metrics, safemode
from av_driver.accel import backend, dlpack, pipeline, twins
from av_driver.data.gguf import open_gguf
from av_driver.data.safetensors import MAX_HEADER, WIDTHS, open_tensors
from av_driver.data.tensorfile import TensorFile
from av_driver.errors import DriverError
from av_driver.tune import select
from av_sdk import storage

TORCH_TYPES = {"BOOL": "bool", "U8": "uint8", "I8": "int8", "I16": "int16", "U16": "uint16", "F16": "float16", "BF16": "bfloat16",
               "I32": "int32", "U32": "uint32", "F32": "float32", "I64": "int64", "U64": "uint64", "F64": "float64"}
# (from, to) -> the kernel steps, each with the type it produces; between the two half types the way leads over F32
CONVERSIONS: dict[tuple[str, str], tuple[tuple[int, str], ...]] = {
    ("F32", "F16"): ((twins.F32_TO_F16, "F16"),), ("F32", "BF16"): ((twins.F32_TO_BF16, "BF16"),),
    ("F16", "F32"): ((twins.F16_TO_F32, "F32"),), ("BF16", "F32"): ((twins.BF16_TO_F32, "F32"),),
    ("BF16", "F16"): ((twins.BF16_TO_F32, "F32"), (twins.F32_TO_F16, "F16")),
    ("F16", "BF16"): ((twins.F16_TO_F32, "F32"), (twins.F32_TO_BF16, "BF16"))}
TORCH_ONLY = ("mps", "xpu")  # Apple and Intel: delivery through PyTorch only (preview, not tested on such hardware)
_sessions: dict[tuple[str, int], backend.Session] = {}
_lock = threading.Lock()


def _named(device: str) -> tuple[str, str]:
    """(kind, number) of a device name, as `AV_DRIVER_GPU` (off, cuda, hip or auto) has it: "off" loads on the processor,
    "cuda" or "hip" picks which of our two backends serves a card."""
    kind, _, number = device.partition(":")
    wanted = os.environ.get("AV_DRIVER_GPU", "").lower()
    if kind in ("cuda", "hip"):
        kind = "cpu" if wanted == "off" or not safemode.allows("gpu") else wanted if wanted in ("cuda", "hip") else kind
    return kind, number


def session_for(device: str) -> backend.Session | None:
    """The session of "cuda:N", "hip:N" or "standin"; None for "cpu"."""
    kind, number = _named(device)
    if kind == "cpu":
        return None
    index = int(number or 0)
    with _lock:
        found = _sessions.get((kind, index))
        if found is None:
            if kind == "cuda":
                from av_driver.accel.cuda import CudaSession

                found = CudaSession(index)
            elif kind == "hip":
                from av_driver.accel.hip import HipSession

                found = HipSession(index)
            elif kind == "standin":
                found = backend.StandinSession()
            else:
                raise DriverError("validation", f"'{device}' is not a device: use cpu, cuda:N or hip:N")
            _sessions[(kind, index)] = found
        return found


def _forget(device: str) -> None:
    """Drops the session of a card that failed, so the next load starts over."""
    kind, number = _named(device)
    with _lock:
        session = _sessions.pop((kind, int(number or 0)), None)
    if session is not None:
        try:
            session.close()
        except (DriverError, OSError):
            pass  # it is gone already


def close_sessions() -> None:
    with _lock:
        for session in _sessions.values():
            session.close()
        _sessions.clear()


def _torch() -> Any:
    try:
        import torch

        return torch
    except ImportError:
        return None


class Model:
    """The tensors of one file: name -> (type, shape, size), and how to read a range of one."""

    def __init__(self, tensors: dict[str, tuple[str, tuple[int, ...], int]], fill: Any) -> None:
        self.tensors, self.fill = tensors, fill


def _header(path: Path) -> tuple[dict[str, tuple[str, tuple[int, ...], int]], dict[str, int]]:
    """The tensors of a local safetensors file and where each starts, from its header alone."""
    with open(path, "rb") as handle:
        head = handle.read(8)
        length = struct.unpack("<Q", head)[0] if len(head) == 8 else -1
        total = path.stat().st_size
        if not 0 <= length <= min(MAX_HEADER, total - 8):
            raise DriverError("integrity_failed", f"'{path}' is not a readable safetensors file")
        try:
            header = json.loads(handle.read(length))
            header.pop("__metadata__", None)
            start = 8 + length
            tensors, offsets = {}, {}
            for name, value in header.items():
                begin, end = value["data_offsets"]
                width = WIDTHS[value["dtype"]]
                shape = tuple(value["shape"])
                elements = 1
                for dim in shape:
                    elements *= dim
                if not 0 <= begin <= end <= total - start or end - begin != elements * width:
                    raise ValueError(name)
                tensors[name] = (value["dtype"], shape, end - begin)
                offsets[name] = start + begin
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise DriverError("integrity_failed", f"'{path}' is not a readable safetensors file: {exc}") from exc
    return tensors, offsets


def file_offsets(path: Path) -> dict[str, int]:
    return _header(path)[1]


def _from_file(path: Path) -> Model:
    tensors, offsets = _header(path)

    def fill(name: str, view: memoryview, offset: int) -> None:
        with open(path, "rb", buffering=0) as source:
            source.seek(offsets[name] + offset)
            done = 0
            while done < len(view):
                count = source.readinto(view[done:])
                if not count:
                    raise DriverError("integrity_failed", f"'{path}' is shorter than its header says")
                done += count

    return Model(tensors, fill)


def _from_tensor_file(file: TensorFile) -> Model:
    tensors = {name: (info.dtype, info.shape, info.size) for name, info in file.tensors.items() if info.exact}

    def fill(name: str, view: memoryview, offset: int) -> None:
        view[:] = file.read_range(file.tensors[name].offset + offset, len(view))

    return Model(tensors, fill)


def _from_gguf(file: TensorFile) -> Model:
    """A GGUF file lists its dimensions innermost first, so they are turned around. Quantized tensors have no element type a
    framework knows: they are handed over as their bytes."""
    tensors: dict[str, tuple[str, tuple[int, ...], int]] = {}
    for name, info in file.tensors.items():
        if info.exact:
            plain = info.dtype in WIDTHS
            tensors[name] = (info.dtype, info.shape[::-1], info.size) if plain else ("U8", (info.size,), info.size)

    def fill(name: str, view: memoryview, offset: int) -> None:
        view[:] = file.read_range(file.tensors[name].offset + offset, len(view))

    return Model(tensors, fill)


def _local_gguf(path: Path) -> Model:
    size = path.stat().st_size

    def read(digest: str, piece: int, offset: int, length: int) -> bytes:
        with open(path, "rb") as source:
            source.seek(offset)
            return source.read(length)

    entry = storage.FileEntry(path.name, size, "", "model", "whole", (storage.Piece("", 0, size),))
    return _from_gguf(open_gguf(storage.Snapshot("0" * 64, "", 0.0, {path.name: entry}), path.name, read))


def open_model(source: Any, path: str | None = None, read: Any = None) -> Model:
    """`source` is a local safetensors or GGUF file, or a `Snapshot` (then `path` names the file in it and `read` is a verified
    reader such as `ObjectService.read`)."""
    if isinstance(source, TensorFile):
        return _from_tensor_file(source)
    if isinstance(source, storage.Snapshot):
        if path is None or read is None:
            raise DriverError("validation", "a snapshot needs the path of the file in it and a verified reader")
        if path.lower().endswith(".gguf"):
            return _from_gguf(open_gguf(source, path, read))
        return _from_tensor_file(open_tensors(source, path, read))
    local = Path(source)
    return _local_gguf(local) if local.suffix.lower() == ".gguf" else _from_file(local)


def _selected(model: Model, names: Sequence[str] | None) -> list[str]:
    if names is None:
        return list(model.tensors)
    missing = [n for n in names if n not in model.tensors]
    if missing:
        raise DriverError("not_found", f"the model has no tensor '{missing[0]}'")
    return list(names)


def _sources(model: Model, names: Sequence[str]) -> list[pipeline.Source]:
    def source(name: str) -> pipeline.Source:
        return pipeline.Source(model.tensors[name][2], lambda view, offset: model.fill(name, view, offset))

    return [source(name) for name in names]


def _target_types(model: Model, names: Sequence[str], dtype: str | None) -> list[str]:
    if dtype is None:
        return [model.tensors[n][0] for n in names]
    out = []
    for name in names:
        have = model.tensors[name][0]
        if have != dtype and have.startswith(("F", "BF")) and (have, dtype) not in CONVERSIONS:
            raise DriverError("validation", f"converting {have} to {dtype} is not supported")
        out.append(dtype if (have, dtype) in CONVERSIONS else have)  # integer and bool tensors keep their type
    return out


def load_safetensors(source: Any, device: str = "cuda:0", names: Sequence[str] | None = None, dtype: str | None = None, *,
                     path: str | None = None, read: Any = None, verify_device: bool = False, chunk: int | None = None,
                     buffers: int = pipeline.BUFFERS, cancelled: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    """name -> tensor on `device`: PyTorch tensors, or `DeviceTensor` (DLPack) without PyTorch. `dtype` is a safetensors type
    name such as "F16". When the card is out of memory smaller buffers are tried, then the processor, with a warning."""
    chunk = chunk or int(select.choice("gpu_chunk", str(pipeline.CHUNK)))
    model = open_model(source, path, read)
    wanted = _selected(model, names)
    types = _target_types(model, wanted, dtype)
    if device.partition(":")[0] in TORCH_ONLY:
        if _torch() is None:
            raise DriverError("driver_required", f"loading to {device} needs PyTorch")
        return {name: tensor.to(device) for name, tensor in _load_on_processor(model, wanted, types).items()}
    small, lost = False, False
    while True:
        session = session_for(device)  # a card that is not there is an error: only one that stops working is worked around
        if session is None:
            return _load_on_processor(model, wanted, types)
        try:
            began = time.monotonic()
            loaded = _load_on_card(session, model, wanted, types, min(chunk, 4 << 20) if small else chunk, 2 if small else buffers,
                                   verify_device, cancelled)
            metrics.record_gpu(sum(model.tensors[name][2] for name in wanted), time.monotonic() - began)
            return loaded
        except DriverError as error:
            if error.reason == "disk_full" and not small:
                small = True
            elif error.reason == "driver_required" and not lost:  # for example after the graphics driver was reset
                lost = True
                _forget(device)
            elif error.reason in ("disk_full", "driver_required"):
                what = "is out of memory" if error.reason == "disk_full" else f"stopped working ({error})"
                warnings.warn(f"{device} {what}: the tensors are loaded on the processor", stacklevel=2)
                return _load_on_processor(model, wanted, types)
            else:
                raise


def torch_for(kind: str) -> Any:
    """PyTorch, when its tensors live on the same make of card as a session of `kind`, else None. "cuda" in a ROCm build of
    PyTorch is the AMD card: handing its address to the other runtime crashes the process."""
    torch = _torch()
    if torch is None or kind not in ("cuda", "hip"):
        return None
    version = getattr(torch, "version", None)
    built = "hip" if getattr(version, "hip", None) else "cuda" if getattr(version, "cuda", None) else ""
    return torch if built == kind else None


def _load_on_card(session: backend.Session, model: Model, names: list[str], types: list[str], chunk: int, buffers: int,
                  verify: bool, cancelled: Callable[[], bool]) -> dict[str, Any]:
    torch = torch_for(session.device.kind)
    out: dict[str, Any] = {}
    staged: list[tuple[int, int, str, str]] = []  # (raw address, target address, from, to)
    addresses: list[int] = []
    try:
        for name, target in zip(names, types):
            have, shape, size = model.tensors[name]
            elements = size // WIDTHS[have]
            tensor: Any
            if torch is not None:  # pragma: no cover - PyTorch on a real card: tests/driver/accel/test_live_gpu.py
                try:
                    tensor = torch.empty(shape, dtype=getattr(torch, TORCH_TYPES[target]), device=f"cuda:{session.device.index}")
                except torch.cuda.OutOfMemoryError as exc:
                    raise DriverError("disk_full", str(exc)) from exc
                address = tensor.data_ptr() if elements else 0
            else:
                address = session.alloc(elements * WIDTHS[target])
                tensor = dlpack.DeviceTensor(session, address, target, shape, elements * WIDTHS[target])
            out[name] = tensor
            if target != have and elements:
                raw = session.alloc(size)
                staged.append((raw, address, have, target))
                addresses.append(raw)
            else:
                addresses.append(address)
        pipeline.run(session, _sources(model, names), addresses, chunk=chunk, buffers=buffers, verify=verify, cancelled=cancelled)
        for raw, address, have, target in staged:
            elements = model.tensors[names[addresses.index(raw)]][2] // WIDTHS[have]
            _convert(session, raw, address, elements, CONVERSIONS[(have, target)])
        return out
    except BaseException:
        for tensor in out.values():
            if isinstance(tensor, dlpack.DeviceTensor):
                tensor.free()
        raise
    finally:
        for raw, *_ in staged:
            session.free(raw)


def _convert(session: backend.Session, source: int, target: int, elements: int, steps: tuple[tuple[int, str], ...]) -> None:
    between = [session.alloc(elements * WIDTHS[kind]) for _, kind in steps[:-1]]
    try:
        places = [source, *between, target]
        for number, (kernel, _) in enumerate(steps):
            session.run("av_convert", [("p", places[number]), ("p", places[number + 1]), ("u64", elements), ("u32", kernel),
                                          ("f32", 1.0)], elements)
    finally:
        for address in between:
            session.free(address)


def _load_on_processor(model: Model, names: list[str], types: list[str]) -> dict[str, Any]:
    torch = _torch()
    out: dict[str, Any] = {}
    for name, target in zip(names, types):
        have, shape, size = model.tensors[name]
        data = bytearray(size)
        model.fill(name, memoryview(data), 0)
        if target != have:
            for kernel, _ in CONVERSIONS[(have, target)]:
                data = bytearray(twins.convert(bytes(data), kernel))
        if torch is None:
            out[name] = (target, shape, bytes(data))
        else:
            kind = getattr(torch, TORCH_TYPES[target])
            out[name] = torch.frombuffer(data, dtype=kind).reshape(shape) if data else torch.empty(shape, dtype=kind)
    return out


def load_into(module: Any, source: Any, device: str = "cuda:0", **options: Any) -> list[str]:
    """Loads the file's tensors into the module's own parameters and buffers. Names and shapes must match; returns the names."""
    state = module.state_dict()
    model = open_model(source, options.get("path"), options.get("read"))
    missing = sorted(set(state) ^ set(model.tensors))
    if missing:
        raise DriverError("validation", f"the file and the model differ, for example at '{missing[0]}'")
    for name, value in state.items():
        if tuple(value.shape) != model.tensors[name][1]:
            raise DriverError("validation", f"'{name}' has shape {model.tensors[name][1]} in the file and {tuple(value.shape)} in the model")
    loaded = load_safetensors(source, device, **options)
    if any(isinstance(tensor, dlpack.DeviceTensor) for tensor in loaded.values()) and device.partition(":")[0] != "standin":
        raise DriverError("validation", f"the PyTorch installed here cannot hold tensors on '{device}'")
    for name, value in state.items():
        value.copy_(loaded[name])
    return sorted(state)


def _bytes_of(item: Any) -> int:
    if isinstance(item, dict):
        return sum(_bytes_of(v) for v in item.values())
    if isinstance(item, (tuple, list)):
        return sum(_bytes_of(v) for v in item)
    if hasattr(item, "element_size"):
        return int(item.element_size() * item.nelement())
    return 0


class DeviceLoader:
    """Iterates `dataset` and keeps the next `prefetch` batches ready on the device, but never more of them than fit in
    `budget` bytes (at least one). Batches are tensors, or tuples, lists and dicts of them; anything else is passed through."""

    def __init__(self, dataset: Iterable[Any], device: str = "cuda:0", prefetch: int = 2, budget: int | None = None) -> None:
        self.dataset, self.device, self.prefetch, self.budget = dataset, device, max(1, prefetch), budget

    def _move(self, item: Any) -> Any:
        if isinstance(item, dict):
            return {k: self._move(v) for k, v in item.items()}
        if isinstance(item, (tuple, list)):
            return type(item)(self._move(v) for v in item)
        if hasattr(item, "to") and hasattr(item, "pin_memory"):
            if self.device.startswith("cuda"):
                return item.pin_memory().to(self.device, non_blocking=True)
            return item.to(self.device)
        return item

    def __iter__(self) -> Iterator[Any]:
        ready: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=self.prefetch)
        stop = threading.Event()
        room = threading.Condition()
        held = [0]  # bytes of the batches that wait

        def wait_for_room(size: int) -> None:
            if self.budget is None:
                return
            with room:
                while held[0] and held[0] + size > self.budget and not stop.is_set():
                    room.wait(0.1)
                held[0] += size

        def put(entry: tuple[str, Any]) -> None:
            while not stop.is_set():
                try:
                    ready.put(entry, timeout=0.1)
                    return
                except queue.Full:
                    continue

        def work() -> None:
            try:
                for item in self.dataset:
                    wait_for_room(_bytes_of(item))
                    put(("item", self._move(item)))
                    if stop.is_set():
                        return
                put(("end", None))
            except BaseException as error:  # reported to the consumer
                put(("error", error))

        thread = threading.Thread(target=work, daemon=True, name="av-driver-prefetch")
        thread.start()
        try:
            while True:
                kind, value = ready.get()
                if kind == "end":
                    return
                if kind == "error":
                    raise value
                with room:
                    held[0] = max(0, held[0] - _bytes_of(value))
                    room.notify()
                yield value
        finally:
            stop.set()
            thread.join(timeout=5)
