"""Saving a model from the card as a committed checkpoint (`DriverSave`). The program waits only while the tensors are copied
(on the card when there is room, else into pinned memory), so the checkpoint is the state of one moment; the way off the card,
writing the file, hashing and the commit happen in the background, and the save is
reported as done only when the commit exists. The file is byte for byte what `safetensors.torch.save_file` writes, so unchanged
tensors take no new space."""
from __future__ import annotations

import json
import shutil
import struct
import tempfile
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from av_driver.accel import control, dlpack, loader
from av_driver.data.safetensors import WIDTHS
from av_driver.errors import DriverError
from av_driver.rules import save as rule
from av_sdk import storage

# safetensors' own order of types: the file lists tensors from the last of these to the first, then by name
ORDER = ("BOOL", "U8", "I8", "I16", "U16", "F16", "BF16", "I32", "U32", "F32", "F64", "I64", "U64")
RESERVE = 512 << 20  # bytes left free on the card beside the copy
Copied = dict[str, tuple[str, tuple[int, ...], bytes]]
Commit = Callable[[Path, str], str]  # (the written file, message) -> commit hash


def hold(tensors: Mapping[str, Any]) -> dict[str, Any]:
    """A private copy of every tensor as it is now, made as fast as possible: the program may change its own right after."""
    out: dict[str, Any] = {}
    need = sum(t.numel() * t.element_size() for t in tensors.values() if getattr(t, "is_cuda", False))
    on_card = bool(need) and loader._torch().cuda.mem_get_info()[0] > need + RESERVE
    for name, tensor in tensors.items():
        if isinstance(tensor, dlpack.DeviceTensor):
            out[name] = (tensor.dtype, tensor.shape, tensor.tobytes())
        elif not tensor.is_cuda:
            out[name] = tensor.detach().clone()
        elif on_card:
            out[name] = tensor.detach().clone()
        else:
            torch = loader._torch()
            out[name] = torch.empty(tensor.shape, dtype=tensor.dtype, pin_memory=True).copy_(tensor.detach())
    return out


def snapshot(tensors: Mapping[str, Any]) -> Copied:
    """The values of every tensor as they are now, in processor memory: PyTorch tensors or `DeviceTensor`."""
    out: Copied = {}
    for name, tensor in tensors.items():
        if isinstance(tensor, tuple):  # held already as bytes
            out[name] = tensor
            continue
        if isinstance(tensor, dlpack.DeviceTensor):
            out[name] = (tensor.dtype, tensor.shape, tensor.tobytes())
            continue
        torch = loader._torch()
        text = str(tensor.dtype).removeprefix("torch.")
        dtype = next((t for t, torch_name in loader.TORCH_TYPES.items() if torch_name == text), None)
        if dtype is None:
            raise DriverError("validation", f"tensor '{name}' has the type {text}, which a safetensors file cannot hold")
        flat = tensor.detach().cpu().contiguous().reshape(-1)
        data = flat.view(torch.uint8).numpy().tobytes() if flat.numel() else b""
        out[name] = (dtype, tuple(tensor.shape), data)
    return out


def write_file(path: Path, tensors: Copied, metadata: Mapping[str, str] | None = None) -> None:
    order = sorted(tensors, key=lambda n: (-ORDER.index(tensors[n][0]), n))
    header: dict[str, Any] = {"__metadata__": dict(metadata)} if metadata else {}
    at = 0
    for name in order:
        dtype, shape, data = tensors[name]
        elements = 1
        for dim in shape:
            elements *= dim
        if len(data) != elements * WIDTHS[dtype]:
            raise DriverError("validation", f"tensor '{name}' does not have the length of its shape")
        header[name] = {"dtype": dtype, "shape": list(shape), "data_offsets": [at, at + len(data)]}
        at += len(data)
    text = json.dumps(header, separators=(",", ":"), ensure_ascii=False).encode()
    text += b" " * (-len(text) % 8)
    with open(path, "wb") as out:
        out.write(struct.pack("<Q", len(text)) + text)
        for name in order:
            out.write(tensors[name][2])


def repository_commit(repo_root: str, path: str, branch: str, push: bool = False) -> Commit:
    """Commits the file as `path` on `branch` through the single commit writer, without touching the working folder."""
    def commit(written: Path, message: str) -> str:
        repository = storage.open_repository(repo_root)
        tip = repository.branches().get(branch)
        try:
            return storage.commit_changes(repository, tip, branch, {path: written}, message, push=push).commit
        except storage.StorageError as exc:
            if exc.reason == "nothing_to_commit" and tip:
                return tip  # the same values are committed already
            raise

    return commit


@dataclass
class Saved:
    """One save: `wait()` returns the commit hash or raises what went wrong."""

    message: str
    state: rule.State = rule.NEW
    commit: str = ""
    error: BaseException | None = None
    done: threading.Event = field(default_factory=threading.Event)

    @property
    def phase(self) -> str:
        return self.state[0]

    def wait(self, timeout: float | None = None) -> str:
        if not self.done.wait(timeout):
            raise DriverError("validation", f"the save '{self.message}' is still running")
        if self.error is not None:
            raise self.error
        return self.commit


class Saver:
    """Saves of one model, one at a time. `on_busy` says what a save does while the last one still runs: "wait" or "skip"."""

    def __init__(self, repo_root: str, path: str, branch: str, on_busy: str = "wait", push: bool = False,
                 commit: Commit | None = None, metadata: Mapping[str, str] | None = None) -> None:
        if PurePosixPath(path).is_absolute() or ".." in PurePosixPath(path).parts:
            raise DriverError("validation", f"'{path}' must be a path inside the repository")
        if on_busy not in ("wait", "skip"):
            raise DriverError("validation", "on_busy is 'wait' or 'skip'")
        self.name, self.on_busy, self.metadata = PurePosixPath(path).name, on_busy, metadata
        self.commit = commit or repository_commit(repo_root, path, branch, push)
        self.last: Saved | None = None
        self._thread: threading.Thread | None = None

    def save(self, tensors: Mapping[str, Any], message: str) -> Saved | None:
        """Returns once the values are copied; None when this save was skipped."""
        busy = self._thread is not None and self._thread.is_alive()
        choice = rule.decide(busy, self.on_busy)
        if choice == "skip":
            return None
        if choice == "wait" and self._thread is not None:
            self._thread.join()
        job = Saved(message)
        job.state = rule.step(job.state, "save")
        copied = hold(tensors)
        job.state = rule.step(job.state, "copied")
        control.record_save(self.name, message, "writing")
        self.last = job
        self._thread = threading.Thread(target=self._write, args=(job, copied), name="av-driver-save")
        self._thread.start()  # not a daemon: the interpreter waits for it, so a save is not lost at exit
        return job

    def _write(self, job: Saved, copied: dict[str, Any]) -> None:
        folder = Path(tempfile.mkdtemp(prefix="av-save-"))
        try:
            values = snapshot(copied)
            copied.clear()  # the copy on the card is not needed while the file is written
            write_file(folder / self.name, values, self.metadata)
            job.commit = self.commit(folder / self.name, job.message)
            job.state = rule.step(job.state, "committed")
            control.record_save(self.name, job.message, "committed", job.commit)
        except BaseException as exc:  # reported by wait()
            job.error = exc
            job.state = rule.step(job.state, "error")
            control.record_save(self.name, job.message, "failed", error=str(exc))
        finally:
            shutil.rmtree(folder, ignore_errors=True)
            job.done.set()

    def wait(self) -> str:
        """The commit of the last save; raises what went wrong with it."""
        return self.last.wait() if self.last else ""


def save_safetensors(tensors: Mapping[str, Any], repo_root: str, path: str, message: str, branch: str = "checkpoints",
                     push: bool = False, metadata: Mapping[str, str] | None = None) -> Saved:
    """One save without keeping a `Saver`; `.wait()` gives the commit."""
    saver = Saver(repo_root, path, branch, push=push, metadata=metadata)
    job = saver.save(tensors, message)
    assert job is not None  # a new saver is never busy
    return job
