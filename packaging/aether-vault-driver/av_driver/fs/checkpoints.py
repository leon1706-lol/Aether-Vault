"""The checkpoint folder: an overlay whose finished files are committed to one branch by themselves. Finished means closed,
unchanged for a moment and, for model files, complete; the shards of one model go together. A commit that fails leaves the
file where it is and says why."""
from __future__ import annotations

import json
import struct
import threading
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

from av_driver.core import faults, trace
from av_driver.errors import DriverError
from av_driver.fs.overlay import Overlay
from av_driver.rules import checkpoint as rule
from av_driver.rules import tensorview
from av_sdk import storage

SETTLE_SECONDS = 3.0
MAX_HEADER = 100 * 1024 * 1024
PROTECTED = frozenset(("main", "master"))


def refusal(repository: Any, branch: str) -> str | None:
    """Why checkpoints may not go to `branch`, or None."""
    if branch in PROTECTED:
        return f"checkpoints are never committed to '{branch}': choose a branch of their own, such as training-run-1"
    if "/" in branch:
        return f"branches are flat (no '/'): use a name such as training-run-1, not '{branch}'"
    if branch == repository.current_branch():
        return f"'{branch}' is checked out in this repository: choose another branch"
    return None


def valid(path: str, source: Path) -> bool:
    """False for a model file that is not complete yet."""
    if not path.lower().endswith(".safetensors"):
        return True
    try:
        size = source.stat().st_size
        with open(source, "rb") as handle:
            start = handle.read(8)
            length = struct.unpack("<Q", start)[0]
            if length > MAX_HEADER or 8 + length > size:
                return False
            header = json.loads(handle.read(length))
        tensors = [(v["data_offsets"][0], v["data_offsets"][1]) for k, v in header.items() if k != "__metadata__"]
        end = max((b for _a, b in tensors), default=0)
        return bool(8 + length + end == size and tensorview.problem(8 + length, size, [(a, b, b - a, 1) for a, b in tensors]) is None)
    except (OSError, ValueError, KeyError, TypeError, IndexError, struct.error):
        return False


def shard_groups(sources: dict[str, Path]) -> list[list[str]]:
    """For every `*.safetensors.index.json`: the index and the shards it names, in the index's folder."""
    groups = []
    for path, source in sources.items():
        if not path.endswith(".safetensors.index.json"):
            continue
        folder = path.rpartition("/")[0]
        try:
            names = sorted(set(json.loads(source.read_bytes())["weight_map"].values()))
            members = [f"{folder}/{name}" if folder else str(name) for name in names]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            members = [path + " (unreadable)"]  # an index still being written holds its group back
        groups.append([path, *members])
    return groups


class Periodic:
    """A worker with a thread of its own. Stopping it ends the thread and, unless told otherwise, does one last round."""

    _stop: threading.Event
    _thread: threading.Thread | None
    run_once: Callable[..., object]

    def stop(self, final: bool = True) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(120)
        if final:
            self.run_once(final=True)


class Committer(Periodic):
    def __init__(self, overlay: Overlay, root: str, branch: str, settle: float = SETTLE_SECONDS,
                 changed: Callable[[str], None] = lambda commit: None) -> None:
        self.overlay, self.root, self.branch, self.settle, self.changed = overlay, root, branch, settle, changed
        self.commits: list[str] = []
        self.last_error: str | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def _ready(self, final: bool) -> list[str]:
        states = self.overlay.upper_states()
        sources = {path: self.overlay.files_dir / str(self.overlay.view[path][1]) for path in states}
        for path, (opened, _quiet, _version) in states.items():
            if not opened:  # about to be read as a whole
                self.overlay.upper(int(self.overlay.view[path][1]))
        files = {}
        for path, (opened, quiet, _version) in states.items():
            name = path.rpartition("/")[2]
            files[path] = (rule.is_ready(opened, quiet, 0.0 if final else self.settle, rule.is_temporary(name),
                                         valid(path, sources[path])), True)
        groups = shard_groups(sources)
        for group in groups:  # members that are already committed count as present
            for member in group:
                if member not in files and member in self.overlay.snapshot.files:
                    files[member] = (True, False)
        return rule.choose(files, groups)

    def run_once(self, final: bool = False) -> str | None:
        """Commits what is finished now; the new commit, or None. `final` (at unmount) skips the waiting."""
        with self._lock:
            chosen = self._ready(final)
            if not chosen:
                return None
            versions = {path: state[2] for path, state in self.overlay.upper_states().items() if path in chosen}
            try:
                repository = storage.open_repository(self.root)
                problem = refusal(repository, self.branch)
                if problem:
                    raise DriverError("validation", problem)
                frozen, reason = repository.frozen()
                if frozen:
                    raise DriverError("validation", f"the project is frozen ({reason or 'no reason given'}): checkpoints wait")
                self.overlay.save_point("before commit")
                sources: dict[str, Any] = dict(self.overlay.freeze(chosen))
                tip = repository.branches().get(self.branch)
                names = ", ".join(chosen[:3]) + (f" and {len(chosen) - 3} more" if len(chosen) > 3 else "")
                faults.point("checkpoint.before-commit")
                try:
                    result = storage.commit_changes(repository, tip or self.overlay.snapshot.commit, self.branch, sources,
                                                    f"checkpoint: {names}", push=True)
                except storage.StorageError as error:
                    if error.reason != "nothing_to_commit" or not tip:
                        raise
                    # The branch holds these files already (a stop after the commit, before the folder took note of it).
                    self.overlay.adopt_commit(repository.resolve(tip), versions)
                    return None
                faults.point("checkpoint.after-commit")
                fresh = repository.resolve(result.commit)
                trace.committed(repository.objects, fresh, sources)
                self.overlay.adopt_commit(fresh, versions)
            except (storage.StorageError, DriverError, OSError) as error:
                self.overlay.thaw()
                if getattr(error, "reason", "") == "nothing_to_commit":
                    return None
                self.last_error = str(error)
                return None
            self.last_error = None
            self.commits.append(result.commit)
        self.changed(result.commit)
        return str(result.commit)

    def start(self, every: float = 1.0) -> None:
        def loop() -> None:
            while not self._stop.wait(every):
                try:
                    self.run_once()
                except Exception as error:  # a fault nobody foresaw must not end the folder's commits without a word
                    self.overlay.thaw()
                    self.last_error = f"{type(error).__name__}: {error}"
                    traceback.print_exc()

        self._thread = threading.Thread(target=loop, name="checkpoints", daemon=True)
        self._thread.start()

    def status(self) -> dict[str, Any]:
        waiting = sorted(self.overlay.upper_states())
        return {"branch": self.branch, "commits": list(self.commits), "waiting": waiting, "last_error": self.last_error}
