"""Write-back: what is written to the folder becomes commits and reaches the registry by itself. Files are safe in the
overlay first, then committed in groups, then sent. The registry's branch only moves forward: changes of others to other
files are kept by committing on top of them, and a change to the same file sends ours to a branch of their own."""
from __future__ import annotations

import datetime
import threading
import time
import traceback
from collections.abc import Callable
from typing import Any

from av_driver.core import faults
from av_driver.errors import DriverError
from av_driver.fs import checkpoints
from av_driver.fs.overlay import Overlay
from av_driver.rules import checkpoint as ready_rule
from av_driver.rules import writeback as rule
from av_sdk import storage

SETTLE_SECONDS = 5.0
GROUP_BYTES = 256 * 1024 * 1024
UNSENT_LIMIT = 10 * 1024 * 1024 * 1024


def temporary(path: str) -> bool:
    """A name a program uses while it is still writing. Unlike a checkpoint folder, ordinary dot files count as files."""
    name = path.rpartition("/")[2]
    return ready_rule.is_temporary(name.lstrip(".") or name)


class Writer:
    def __init__(self, overlay: Overlay, root: str, branch: str, *, name: str, sync: bool = False,
                 settle: float = SETTLE_SECONDS, group: int = GROUP_BYTES, limit: int = UNSENT_LIMIT,
                 changed: Callable[[str, str], None] = lambda commit, branch: None) -> None:
        self.overlay, self.root, self.branch, self.wanted = overlay, root, branch, branch
        self.name, self.settle, self.group, self.limit, self.changed = name, settle, group, limit, changed
        self.commits: list[str] = []
        self.conflicts: list[dict[str, str]] = []
        self.last_error: str | None = None
        self.online = True
        self._unsent = 0  # bytes of commits the registry lacks
        self._stop = threading.Event()
        self.paused = False  # quiet mode: uploads wait, unless the room for unsent data is half used
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        overlay.gate = self.gate
        if sync:
            overlay.on_fsync = self.sync_file

    # -- what is ready -------------------------------------------------------------------------------------

    def _finished(self, final: bool, wanted: str | None) -> tuple[dict[str, str], int]:
        """path -> version of every change that goes into the next commit, and the size of the finished files."""
        states = self.overlay.upper_states()
        changes = self.overlay.changes()
        sources = {p: self.overlay.files_dir / str(self.overlay.view[p][1]) for p in states}
        for p, (opened, _idle, _version) in states.items():
            if not opened or p == wanted:  # about to be read as a whole
                self.overlay.upper(int(self.overlay.view[p][1]))
        files, quiet, size = {}, [], 0
        for path, (opened, idle, _version) in states.items():
            done = path == wanted or ready_rule.is_ready(opened, idle, 0.0 if final else min(self.settle, 1.0),
                                                        temporary(path), checkpoints.valid(path, sources[path]))
            files[path] = (done, True)
            if done:
                quiet.append(idle)
                size += sources[path].stat().st_size
        groups = checkpoints.shard_groups(sources)
        for group in groups:
            for member in group:
                if member not in files and member in self.overlay.snapshot.files:
                    files[member] = (True, False)
        chosen = set(ready_rule.choose(files, groups))
        calm = time.time() - self.overlay.last_change
        others = [p for p in changes if p not in states and not temporary(p)]  # deletions and renames go together
        if others and (final or calm >= min(self.settle, 1.0)):
            chosen.update(others)
            quiet.append(calm)
        if not chosen:
            return {}, size
        pause = min(quiet, default=calm)
        if not (final or wanted or rule.due(int(pause), int(self.settle), size, self.group)):
            return {}, size
        return {p: states[p][2] if p in states else "" for p in chosen}, size

    # -- one round -----------------------------------------------------------------------------------------

    def run_once(self, final: bool = False, wanted: str | None = None) -> str | None:
        """Sends what waits, takes over what others pushed, and commits what is finished. Returns the new commit."""
        with self._lock:
            try:
                made = self._round(final, wanted)
            except (storage.StorageError, DriverError, OSError) as error:
                self.overlay.thaw()
                self.last_error = str(error)
                return None
        if made:
            self.changed(made, self.branch)
        return made

    def _round(self, final: bool, wanted: str | None) -> str | None:
        repository = storage.open_repository(self.root)
        followed = repository.follow(self.branch)
        self.online = followed.online
        if followed.online:
            if repository.queued():
                repository.push_queued()
                followed = repository.follow(self.branch)
            if followed.remote and repository.queued():
                self._moved_on_both_sides(repository, followed.remote)
        tip = repository.branches().get(self.branch) or self.overlay.snapshot.commit
        base = self.overlay.snapshot.commit
        ours = list(self.overlay.changes())
        # A path both sides brought to the same content is no difference (a crash can leave our own commit unadopted).
        theirs = ({p for p in repository.changed_paths(base, tip) if p not in ours or not self._same(repository, tip, p)}
                  if tip != base else set())
        verdict = rule.decide(tip != base, ours, sorted(theirs))
        if verdict == rule.CONFLICT:
            self._step_aside(repository, base)
            tip = base
        versions, _size = self._finished(final, wanted)
        if not versions:
            if verdict == rule.MERGE and not ours and not self.overlay.open_count():
                self.overlay.adopt_commit(repository.resolve(tip), {})
            self._count(repository)
            return None
        frozen, reason = repository.frozen()
        if frozen:
            raise DriverError("validation", f"the project is frozen ({reason or 'no reason given'}): changes wait here")
        self.overlay.save_point("before commit")
        sources = self.overlay.commit_sources()
        chosen = {p: sources[p] for p in versions}
        self.overlay.freeze(list(versions))
        names = ", ".join(sorted(versions)[:3]) + (f" and {len(versions) - 3} more" if len(versions) > 3 else "")
        try:
            faults.point("writeback.before-commit")
            result = storage.commit_changes(repository, tip, self.branch, chosen, f"write-back: {names}", push=True)
            commit = result.commit
            faults.point("writeback.after-commit")
        except storage.StorageError as error:
            if error.reason != "nothing_to_commit":
                raise
            commit = ""  # written, but equal to what is there
        self.overlay.adopt_commit(repository.resolve(commit or tip), versions)
        faults.point("writeback.after-adopt")
        self.last_error = None
        self._count(repository)
        if commit:
            self.commits.append(commit)
        return commit or None

    def _same(self, repository: Any, tip: str, path: str) -> bool:
        """True when the folder's `path` is exactly what `tip` holds."""
        there = repository.resolve(tip).files.get(path)
        here = self.overlay.view.get(path)
        if here is None or there is None:
            return here is None and there is None
        if here[0] == "b":
            return bool(self.overlay.snapshot.files[here[1]].hash == there.hash)
        return storage.verify_file(self.overlay.upper(int(here[1])), there.hash)

    def _aside(self) -> str:
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
        safe = "".join(c if c.isalnum() or c in "-_." else "-" for c in self.name).strip("-.") or "mount"
        return f"writeback-{safe}-{stamp}"

    def _step_aside(self, repository: Any, base: str) -> None:
        aside = self._aside()
        self.conflicts.append({"branch": self.branch, "kept_on": aside,
                               "message": f"'{self.branch}' was changed in the same files by someone else; "
                                          f"your changes are committed to '{aside}' from now on"})
        repository.point_new_branch(aside, base)
        self.branch = aside

    def _moved_on_both_sides(self, repository: Any, remote: str) -> None:
        found = repository.reconcile(self.branch, remote, self._aside(), f"write-back: replayed on {remote[:12]}")
        if found.conflict:
            self.conflicts.append({"branch": self.branch, "kept_on": found.branch,
                                   "message": f"commits made while offline clash with '{self.branch}'; they are on "
                                              f"'{found.branch}'"})
            self.branch = found.branch
        if found.tip and found.tip != self.overlay.snapshot.commit and not self.overlay.changes() and not self.overlay.open_count():
            self.overlay.adopt_commit(repository.resolve(found.tip), {})

    # -- limits and fsync ----------------------------------------------------------------------------------

    def _count(self, repository: Any) -> None:
        self._unsent = sum(repository.added_bytes(commit) for commit in repository.queued())

    def unsent_bytes(self) -> int:
        """Finished data the registry lacks. A file still being written doesn't count, or it could never finish."""
        waiting = sum((self.overlay.files_dir / str(self.overlay.view[p][1])).stat().st_size
                      for p, state in self.overlay.upper_states().items() if state[0] == 0)
        return self._unsent + waiting

    def gate(self, incoming: int) -> None:
        """Called before a write: waits while too much is unsent, so nothing is lost and the disk doesn't fill."""
        while not rule.may_write(self.unsent_bytes(), incoming, self.limit):
            if self._stop.wait(0.2):
                raise DriverError("disk_full", "too much is waiting to be sent and the mount is closing")

    def sync_file(self, path: str) -> None:
        """`--sync`: returns when the registry has this file, or says why it has not."""
        self.run_once(wanted=path)
        with self._lock:
            waiting = storage.open_repository(self.root).queued()
        if waiting or self.last_error or not self.online:
            raise DriverError("unavailable_offline", f"the registry doesn't have {path} yet: {self.last_error or 'it is queued'}")

    # -- running -------------------------------------------------------------------------------------------

    def start(self, every: float = 1.0) -> None:
        def loop() -> None:
            if not self.paused:
                self._guarded()  # what an earlier run could not send goes first
            while not self._stop.wait(every):
                if not self.paused or self.unsent_bytes() * 2 >= self.limit:
                    self._guarded()

        self._thread = threading.Thread(target=loop, name="write-back", daemon=True)
        self._thread.start()

    def _guarded(self) -> None:
        try:
            self.run_once()
        except Exception as error:  # a fault nobody foresaw must not end write-back without a word
            self.overlay.thaw()
            self.last_error = f"{type(error).__name__}: {error}"
            traceback.print_exc()

    def stop(self, final: bool = True) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(120)
        if final:
            self.run_once(final=True)

    def pending(self) -> dict[str, Any]:
        repository = storage.open_repository(self.root)
        return {"local": sorted(self.overlay.changes()), "unsent_commits": len(repository.queued())}

    def status(self) -> dict[str, Any]:
        return {"branch": self.branch, "wanted": self.wanted, "online": self.online, "commits": list(self.commits),
                "conflicts": list(self.conflicts), "last_error": self.last_error, "unsent_bytes": self.unsent_bytes(),
                **self.pending()}
