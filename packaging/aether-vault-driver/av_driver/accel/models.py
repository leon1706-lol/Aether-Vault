"""A model kept on the card that can change to another version of itself (`DriverSwap`): the stored digests say which tensors
differ, and only those are loaded. With room for a second copy the old version stays usable until the new one is complete;
without it the changed tensors are replaced in place and the model is unusable until the switch has finished."""
from __future__ import annotations

import contextlib
import hashlib
import threading
import time
from collections.abc import Iterator
from typing import Any

from av_driver import api
from av_driver.accel import dlpack, loader
from av_driver.cache.hydrate import source_of
from av_driver.cache.service import ObjectService
from av_driver.errors import DriverError
from av_driver.io.engine import Engine
from av_driver.rules import swap
from av_sdk import storage

RESERVE = 256 << 20  # bytes left free on the card beside a second copy


def keys_of(model: loader.Model, source: Any, path: str | None) -> dict[str, str]:
    """name -> type, shape and digest. A layered file of a version names each tensor's digest itself; otherwise the bytes
    are read and hashed here."""
    pieces: dict[str, str] = {}
    if path is not None and hasattr(source, "files"):
        entry = source.files.get(path)
        if entry is not None and entry.kind == "layered":
            pieces = {piece.name: piece.digest for piece in entry.pieces}
    out = {}
    for name, (dtype, shape, size) in model.tensors.items():
        digest = pieces.get(name)
        if digest is None:
            data = bytearray(size)
            model.fill(name, memoryview(data), 0)
            digest = hashlib.sha256(data).hexdigest()
        out[name] = f"{dtype}{list(shape)}:{digest}"
    return out


class ModelSession:
    """`tensors` is the model on `device`; take it inside `with session.paused():` when another thread switches versions.
    `open_version(ref)` gives (source, path, read) of a version, as `loader.open_model` takes them."""

    def __init__(self, open_version: Any, ref: str, device: str = "cuda:0") -> None:
        self.open_version, self.device = open_version, device
        self.ref, self.usable = "", False
        self._controller: Any = None
        self._tensors: dict[str, Any] = {}
        self._keys: dict[str, str] = {}
        self._lock = threading.RLock()
        self.switch(ref)

    @property
    def tensors(self) -> dict[str, Any]:
        with self._lock:
            if not self.usable:
                raise DriverError("validation", "the model is not complete: the last version switch failed, switch again")
            return dict(self._tensors)

    @contextlib.contextmanager
    def paused(self) -> Iterator[dict[str, Any]]:
        """Holds off switching while the program uses the tensors."""
        with self._lock:
            yield self.tensors

    def switch(self, ref: str) -> dict[str, Any]:
        started = time.perf_counter()
        source, path, read = self.open_version(ref)
        model = loader.open_model(source, path, read)
        keys = keys_of(model, source, path)
        have = self._keys if self.usable else {}  # after a failure everything is loaded again
        load, free = swap.plan(have, keys)
        size = sum(model.tensors[name][2] for name in load)
        session = loader.session_for(self.device)
        in_place = session is not None and bool(have) and session.free_bytes() < size + RESERVE
        with self._lock:
            if in_place or not self.usable:
                self.usable = False
                self._drop(free if have else list(self._tensors))
        try:
            fresh = loader.load_safetensors(source, self.device, load, path=path, read=read) if load else {}
        except BaseException:
            held, usable = swap.outcome(have, keys, set(), in_place)
            with self._lock:
                self.usable = usable and bool(held)
            raise
        with self._lock:
            if not in_place:
                self._drop([name for name in free if name in self._tensors])
            self._tensors.update(fresh)
            self._tensors = {name: self._tensors[name] for name in keys}
            self._keys, self.usable, self.ref = keys, True, ref
        return {"ref": ref, "loaded": len(load), "kept": len(keys) - len(load), "bytes": size, "in_place": in_place,
                "seconds": time.perf_counter() - started}

    def apply_to(self, module: Any) -> None:
        """Copies the model into a PyTorch module's own parameters and buffers; names and shapes must match."""
        with self.paused() as tensors:
            state = module.state_dict()
            if set(state) != set(tensors):
                raise DriverError("validation", f"the file and the model differ, for example at '{sorted(set(state) ^ set(tensors))[0]}'")
            for name, value in state.items():
                value.copy_(_as_torch(tensors[name]))

    def _drop(self, names: list[str]) -> None:
        for name in names:
            tensor = self._tensors.pop(name, None)
            if isinstance(tensor, dlpack.DeviceTensor):
                tensor.free()

    def serve(self, name: str, **about: Any) -> None:
        """Lets `av driver model switch NAME` and `release` act on this session while the program runs."""
        from av_driver.accel.control import Controller

        self._controller = Controller(self, name, about)

    def release(self) -> None:
        """Frees the card; the next `switch()` loads the whole model again."""
        with self._lock:
            self.usable = False
            self._drop(list(self._tensors))
            self._keys = {}

    def close(self) -> None:
        if self._controller is not None:
            self._controller.close()
            self._controller = None
        with self._lock:
            self.usable = False
            self._drop(list(self._tensors))
            self._keys = {}
        closer = getattr(self.open_version, "close", None)
        if closer:
            closer()


def _as_torch(tensor: Any) -> Any:
    if isinstance(tensor, dlpack.DeviceTensor):
        torch = loader._torch()
        return torch.from_dlpack(tensor)
    return tensor


class LocalVersions:
    """`open_version` for a file of a local repository: each version is resolved once, and its pieces are served by the
    Driver's cache, which hashes them before anything is read."""

    def __init__(self, repo_root: str, path: str) -> None:
        self.repository = storage.open_repository(repo_root)
        self.path = path
        self.cache = api.open_cache()
        self.engine = Engine(source_of(self.repository), self.cache.partial_dir())
        self.service = ObjectService(self.cache, self.engine, f"local:{self.repository.root}")

    def __call__(self, ref: str) -> tuple[Any, str, Any]:
        return self.repository.resolve(ref), self.path, self.service.read

    def close(self) -> None:
        self.engine.close()
        self.cache.close()


def open_model(repo_root: str, path: str, ref: str = "HEAD", device: str = "cuda:0", name: str | None = None) -> ModelSession:
    """With `name` the session can be switched and released from outside (`av driver model`)."""
    versions = LocalVersions(repo_root, path)
    try:
        session = ModelSession(versions, ref, device)
        if name:
            session.serve(name, repo=str(versions.repository.root), path=path)
        return session
    except BaseException:
        versions.close()
        raise
