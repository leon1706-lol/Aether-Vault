"""The on-disk object cache.

Files are the truth: `objects/<hh>/<rest>` holds the raw verified bytes of one object. The SQLite index (`index.sqlite`) holds
what can be rebuilt or is about rights: sizes, use counts, pins and the grants that say which scope may read what. A rebuilt
index has no grants, so losing it never widens anyone's access."""
from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
import sqlite3
import sys
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from av_driver.core import trace
from av_driver.core.files import make_private
from av_driver.errors import DriverError
from av_driver.rules import cacheindex, eviction, grants, protect, verifylevel

HIGH, LOW = 0.95, 0.85  # start dropping at 95% of the budget, stop at 85%
GRANT_SECONDS = 7 * 24 * 3600
VERIFY_MODES = ("session", "always", "stamp")
_FOREVER = 1 << 62
_LEVEL = {"stamp": verifylevel.STAMP, "session": verifylevel.SESSION, "always": verifylevel.ALWAYS}
_SCHEMA = """
create table if not exists objects(digest text primary key, size integer not null, atime real not null, hits integer not null default 0,
  priority integer not null default 0, mtime_ns integer not null default 0);
create table if not exists grants(scope text not null, digest text not null, expires integer not null, primary key(scope, digest));
create table if not exists pins(name text not null, digest text not null, expires integer, primary key(name, digest));
create table if not exists quotas(scope text primary key, bytes integer not null);
create table if not exists sealed(digest text primary key, measured blob not null);
create table if not exists preferred(digest text primary key, priority integer not null);
-- the sum of objects.size, kept by the database: adding it up for every new object made each one dearer than the last
create table if not exists total(one integer primary key check (one = 1), bytes integer not null);
create trigger if not exists objects_added after insert on objects begin update total set bytes = bytes + new.size; end;
create trigger if not exists objects_gone after delete on objects begin update total set bytes = bytes - old.size; end;
create trigger if not exists objects_resized after update of size on objects
  begin update total set bytes = bytes + new.size - old.size; end;
insert or ignore into total select 1, coalesce(sum(size), 0) from objects;
"""


class _Rows(list):  # type: ignore[type-arg]
    """A statement's rows, already fetched, so no cursor is ever shared between threads."""

    def fetchone(self) -> Any:
        return self[0] if self else None

    def fetchall(self) -> list[Any]:
        return list(self)


class _Index:
    """The cache's one SQLite connection. Every statement runs and fetches under the lock: a connection used by two threads at
    once raises `InterfaceError` or returns another statement's rows."""

    def __init__(self, path: Path, lock: threading.RLock) -> None:
        self._lock = lock
        self._connection = sqlite3.connect(path, check_same_thread=False, isolation_level=None)

    def execute(self, sql: str, parameters: tuple[Any, ...] = ()) -> _Rows:
        with self._lock:
            return _Rows(self._connection.execute(sql, parameters).fetchall())

    def prepare(self) -> None:
        """No sync per statement: the files are the truth and the index can be rebuilt, so a power cut may lose the last
        entries but never damages it. What must not come back afterwards is written with `settle`."""
        with self._lock:
            self._connection.execute("pragma journal_mode=wal")
            self._connection.execute("pragma synchronous=normal")
            self._connection.executescript(f"begin immediate;{_SCHEMA}commit;")  # no object slips in between

    def settle(self) -> None:
        """Puts everything written so far on the disk."""
        self.execute("pragma wal_checkpoint(full)")

    def close(self) -> None:
        with self._lock:
            self._connection.close()


def _copy_hashed(source: Path, dest: Path, block_size: int = 1 << 20) -> str:
    """Copies and hashes what it writes, in one pass: the new file is not opened a second time (on Windows each open of a new
    file is scanned)."""
    h = hashlib.sha256()
    with open(source, "rb") as read, open(dest, "wb") as write:
        while block := read.read(block_size):
            h.update(block)
            write.write(block)
    return h.hexdigest()


def _hash_file(path: Path, block_size: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        while block := handle.read(block_size):
            h.update(block)
    return h.hexdigest()


class Lease:
    """An open object. While any lease exists the entry is protected from eviction."""

    def __init__(self, cache: Cache, digest: str, path: Path) -> None:
        self._cache, self.digest, self.path, self._open = cache, digest, path, True

    def close(self) -> None:
        if self._open:
            self._open = False
            self._cache._release(self.digest)

    def __enter__(self) -> Lease:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


FLUSH_SECONDS, FLUSH_ENTRIES = 2.0, 256
STAMP_TRUSTED = 7 * 86_400  # seconds after a check for which size and date are taken for the content
ROLLING = "#limit:"  # a mount's or workload's own reader: at its cap it drops its oldest entries instead of being refused


class Cache:
    def __init__(self, root: Path, *, budget_bytes: int, verify: str = "session", min_free_bytes: int = 0,
                 clock: Callable[[], float] = time.time, free_bytes: Callable[[Path], int] | None = None,
                 read_block: int = 1 << 20, hash_workers: int = 1) -> None:
        if verify not in VERIFY_MODES:
            raise DriverError("validation", f"verify must be one of {', '.join(VERIFY_MODES)}")
        self.root, self.budget, self.verify, self.min_free = Path(root), budget_bytes, verify, min_free_bytes
        self._clock = clock
        self.read_block, self.hash_workers = max(4096, read_block), max(1, hash_workers)  # from tuning
        self._free = free_bytes or (lambda p: shutil.disk_usage(p).free)
        self._lock = threading.RLock()
        self._storing = [threading.Lock() for _ in range(64)]  # one writer per object; different objects hash side by side
        # Whoever keeps files of the cache open for speed registers how to let go of them: before room is made and at close.
        self.holders: list[Callable[[], None]] = []
        self._leases: dict[str, int] = {}
        self._checked: set[str] = set()
        #: digest -> [last read, reads] not yet in the index: writing on every read cost more than the read itself
        self._touched: dict[str, list[float]] = {}
        self._flushed = clock()
        make_private(self.root)
        for sub in ("objects", "partial", "quarantine"):
            (self.root / sub).mkdir(exist_ok=True)
        self._db = _Index(self.root / "index.sqlite", self._lock)
        try:
            self._db.prepare()
        except sqlite3.DatabaseError:
            self._reset_index()

    # -- paths and the index ------------------------------------------------------------------------------------

    def path_of(self, digest: str) -> Path:
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise DriverError("validation", "a cache key is a 64-character lowercase SHA-256 digest")
        return self.root / "objects" / digest[:2] / digest[2:]

    def partial_dir(self) -> Path:
        return self.root / "partial"

    def _reset_index(self) -> None:
        self._db.close()
        for suffix in ("", "-wal", "-shm"):
            (self.root / f"index.sqlite{suffix}").unlink(missing_ok=True)
        self._db = _Index(self.root / "index.sqlite", self._lock)
        self._db.prepare()

    def rebuild_index(self) -> int:
        """Recreates the index from the files. Sizes and files come back; grants, pins and counters do not, so nobody gains
        a right by this. Returns the number of objects found."""
        with self._lock:
            self._reset_index()
            self._checked.clear()
            found = 0
            for path in (self.root / "objects").glob("*/*"):
                digest = path.parent.name + path.name
                if cacheindex.listed(len(digest), path.is_file()):
                    info = path.stat()
                    self._db.execute("insert into objects(digest,size,atime,mtime_ns) values(?,?,?,?) on conflict(digest) "
                                     "do update set size=excluded.size, atime=excluded.atime, mtime_ns=excluded.mtime_ns",
                                     (digest, info.st_size, self._clock(), info.st_mtime_ns))
                    found += 1
            return found

    # -- putting things in --------------------------------------------------------------------------------------

    def reserve(self, size: int) -> bool:
        """Makes room for `size` more bytes: drops what the policy says until it fits, keeping `min_free_bytes` of disk free.
        False when it cannot be done (too big for the budget, or everything left is protected)."""
        with self._lock:
            if size > self.budget:
                return False
            used = self.used()
            if used + size > self.budget * HIGH or self._free(self.root) - size < self.min_free:
                self.evict(max(0, int(self.budget * LOW) - size))
            return self.used() + size <= self.budget and self._free(self.root) - size >= self.min_free

    def set_quota(self, scope: str, size: int | None) -> None:
        """Caps what one scope (a workload, a user) may hold; None removes the cap."""
        if size is None:
            self._db.execute("delete from quotas where scope=?", (scope,))
        else:
            self._db.execute("insert or replace into quotas(scope,bytes) values(?,?)", (scope, size))

    def quota_of(self, scope: str) -> int | None:
        row = self._db.execute("select bytes from quotas where scope=?", (scope,)).fetchone()
        return None if row is None else int(row[0])

    def usage(self, scope: str) -> int:
        """Bytes of the objects this scope holds a grant for."""
        return int(self._db.execute("select coalesce(sum(o.size),0) from objects o join grants g on g.digest=o.digest where g.scope=?",
                                    (scope,)).fetchone()[0])

    def adopt(self, source: Path, digest: str, scope: str, *, ttl: int = GRANT_SECONDS, move: bool = False) -> Path:
        """Takes a file the engine already verified, stores it under its digest and grants `scope` the right to read it.
        The bytes are hashed here again, because this is the one place that writes into the store. `move` takes the file
        itself instead of copying it; several readers of one shared download may all ask for that, and the first moves it."""
        with self._storing[int(digest[:4], 16) % len(self._storing)]:
            target = self.path_of(digest)
            if move and not source.is_file() and target.is_file():
                self.grant(scope, digest, ttl)  # this scope's own download, already stored by another of its readers
                return target
            return self._store(source, digest, scope, ttl, move)

    def adopt_local(self, source: Path, digest: str, scope: str, *, ttl: int = GRANT_SECONDS) -> Path:
        """Takes an object straight from a local repository: a second name for the same file where the system allows a
        file to be removed while it is read, else a copy made by the system. Hashed once, as it lands in the store."""
        with self._storing[int(digest[:4], 16) % len(self._storing)]:
            target = self.path_of(digest)
            if target.is_file():
                return self._store(target, digest, scope, ttl, False)
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(f"{target.name}.in.{os.getpid()}.{threading.get_ident()}")
            try:
                got = None
                # Windows: a cached file held open would stop `av gc` from removing the repository's name for it.
                if os.name == "nt":
                    got = _copy_hashed(source, tmp)
                else:
                    try:
                        os.link(source, tmp)
                    except OSError:  # another disk, or a file system without links
                        got = _copy_hashed(source, tmp)
                return self._store(tmp, digest, scope, ttl, True, got)
            finally:
                tmp.unlink(missing_ok=True)

    def _store(self, source: Path, digest: str, scope: str, ttl: int, move: bool, got: str | None = None) -> Path:
        """`got` is the hash of the bytes in `source` when the caller took it while writing them."""
        target = self.path_of(digest)
        got = got or _hash_file(source)
        trace.emit("arrive", digest, got)
        if got != digest:
            raise DriverError("integrity_failed", f"object {digest[:12]} does not match its hash")
        size = source.stat().st_size
        with self._lock:
            quota = self._db.execute("select bytes from quotas where scope=?", (scope,)).fetchone()
            if quota is not None and not self.may_read(scope, digest) and self.usage(scope) + size > quota[0] \
                    and not (ROLLING in scope and size <= quota[0] and self._trim(scope, quota[0] - size)):
                raise DriverError("quota_exceeded", f"{scope} would hold more than its limit of {quota[0]} bytes")
            if not target.is_file():
                if not self.reserve(size):
                    raise DriverError("disk_full", f"the cache has no room for {size} bytes")
                target.parent.mkdir(parents=True, exist_ok=True)
                tmp = target.with_name(target.name + f".tmp.{os.getpid()}.{threading.get_ident()}")
                try:
                    if move:
                        source.replace(tmp)
                    else:
                        shutil.copyfile(source, tmp)
                    tmp.replace(target)
                finally:
                    tmp.unlink(missing_ok=True)
                row = (digest, size, self._clock(), target.stat().st_mtime_ns, digest)
            else:
                row = None
            self._db.execute("begin")  # the object and the right to read it, written once
            try:
                if row is not None:
                    self._db.execute("insert into objects(digest,size,atime,hits,mtime_ns,priority) "
                                     "values(?,?,?,0,?,coalesce((select priority from preferred where digest=?),0)) "
                                     "on conflict(digest) do update set size=excluded.size, atime=excluded.atime, hits=0, "
                                     "mtime_ns=excluded.mtime_ns, priority=excluded.priority", row)
                self._checked.add(digest)
                self.grant(scope, digest, ttl)
            finally:
                self._db.execute("commit")
            self._seal(digest, target)
        return target

    def _seal(self, digest: str, path: Path) -> None:
        """Where the file system has fs-verity: the kernel then refuses changed bytes, so repeat checks can be spared. The
        bytes are hashed again after sealing, so nothing that slipped in between is ever trusted."""
        if not sys.platform.startswith("linux"):
            return
        from av_driver import kernel

        try:
            if kernel.seal_file(str(path)):
                measured = kernel.measure_file(str(path))
                if measured is not None and _hash_file(path) == digest:
                    self._db.execute("insert or replace into sealed(digest,measured) values(?,?)", (digest, measured))
        except OSError:  # sealing is only ever a saving
            pass

    def _still_sealed(self, digest: str, path: Path) -> bool:
        row = self._db.execute("select measured from sealed where digest=?", (digest,)).fetchone()
        if row is None:
            return False
        from av_driver import kernel

        return kernel.measure_file(str(path)) == row[0]

    # -- reading ------------------------------------------------------------------------------------------------

    def grant(self, scope: str, digest: str, ttl: int = GRANT_SECONDS) -> None:
        self._db.execute("insert or replace into grants(scope,digest,expires) values(?,?,?)", (scope, digest, int(self._clock()) + ttl))

    def revoke(self, scope: str) -> None:
        """Logout, lock, or a 401/403: the scope loses every right at once."""
        with self._lock:
            self._db.execute("delete from grants where scope=?", (scope,))
            self._db.settle()

    def revoke_remote(self) -> None:
        """A sign-out or lock: every reader of a registry loses every right. Readers of local repositories keep theirs."""
        with self._lock:
            self._db.execute("delete from grants where scope like 'remote:%'")
            self._db.settle()

    def may_read(self, scope: str, digest: str) -> bool:
        rows = self._db.execute("select scope,digest,expires from grants where scope=? and digest=?", (scope, digest)).fetchall()
        return grants.allowed(rows, scope, digest, int(self._clock()))

    def expire_grants(self) -> int:
        with self._lock:
            before = self._db.execute("select count(*) from grants").fetchone()[0]
            self._db.execute("delete from grants where expires<=?", (int(self._clock()),))
            return int(before - self._db.execute("select count(*) from grants").fetchone()[0])

    def open(self, scope: str, digest: str) -> Lease | None:
        """A lease on the object when `scope` may read it and its bytes are still right; otherwise None. A damaged entry is
        quarantined on the way, so the next caller fetches it again."""
        with self._lock:
            if not self.may_read(scope, digest):
                return None
            path = self.path_of(digest)
            row = self._db.execute("select size,mtime_ns from objects where digest=?", (digest,)).fetchone()
            if row is None or not path.is_file():
                self._forget(digest)
                return None
            if not self._trusted(digest, path, row):
                self._quarantine(digest, path)
                return None
            trace.emit("serve", digest)
            now = self._clock()
            seen = self._touched.setdefault(digest, [now, 0])
            seen[0], seen[1] = now, seen[1] + 1
            if now - self._flushed >= FLUSH_SECONDS or len(self._touched) >= FLUSH_ENTRIES:
                self._flush()
            self._leases[digest] = self._leases.get(digest, 0) + 1
            return Lease(self, digest, path)

    def _trusted(self, digest: str, path: Path, row: tuple[int, int]) -> bool:
        info = path.stat()
        if info.st_size != row[0]:
            return False
        level = verifylevel.effective(_LEVEL[self.verify], 0, 0)
        recent = info.st_mtime_ns == row[1] and time.time() - info.st_mtime < STAMP_TRUSTED  # a stamp is not trusted for ever
        if not verifylevel.must_verify(level, False, digest in self._checked, recent, self._still_sealed(digest, path)):
            if digest not in self._checked:
                trace.emit("trust", digest)
            return True
        got = _hash_file(path)
        trace.emit("arrive", digest, got)
        ok = got == digest
        if ok:
            self._checked.add(digest)
            if time.time() - info.st_mtime >= STAMP_TRUSTED:
                self._restamp(digest, path)
            self._seal(digest, path)
        return ok

    def _restamp(self, digest: str, path: Path) -> None:
        """The content was just checked: the week of trust starts again."""
        with contextlib.suppress(OSError):
            os.utime(path)
            self._db.execute("update objects set mtime_ns=? where digest=?", (path.stat().st_mtime_ns, digest))

    def _flush(self) -> None:
        """Puts the remembered reads into the index, in one transaction. Losing them in a crash only ages the entries."""
        with self._lock:
            pending, self._touched, self._flushed = self._touched, {}, self._clock()
            if not pending:
                return
            self._db.execute("begin")
            for digest, (atime, reads) in pending.items():
                self._db.execute("update objects set atime=?, hits=hits+? where digest=?", (atime, int(reads), digest))
            self._db.execute("commit")

    def _forget(self, digest: str) -> None:
        """The object is gone from disk: its row and every grant for it go too, so nobody is told it is cached."""
        trace.emit("evict", digest)
        self._db.execute("delete from objects where digest=?", (digest,))
        self._db.execute("delete from sealed where digest=?", (digest,))
        self._db.execute("delete from grants where digest=?", (digest,))

    def _release(self, digest: str) -> None:
        with self._lock:
            left = self._leases.get(digest, 0) - 1
            if left > 0:
                self._leases[digest] = left
            else:
                self._leases.pop(digest, None)

    def _quarantine(self, digest: str, path: Path) -> None:
        self._checked.discard(digest)
        target = self.root / "quarantine" / f"{digest}.{int(self._clock())}"
        with contextlib.suppress(OSError):
            path.replace(target)
        path.unlink(missing_ok=True)
        self._forget(digest)

    # -- pins and priorities ------------------------------------------------------------------------------------

    def pin(self, name: str, digest: str, ttl: float | None = None) -> None:
        """Keeps `digest` from eviction under `name` until unpinned, or for `ttl` seconds when given (a job's hold ends by itself)."""
        expires = None if ttl is None else int(self._clock() + ttl)
        self._db.execute("insert or replace into pins(name,digest,expires) values(?,?,?)", (name, digest, expires))

    def unpin(self, name: str, digest: str | None = None) -> None:
        if digest is None:
            self._db.execute("delete from pins where name=?", (name,))
        else:
            self._db.execute("delete from pins where name=? and digest=?", (name, digest))

    def prefer(self, digest: str, priority: int) -> None:
        """The user's own priority for an object, kept for when it is fetched later too; 0 forgets it."""
        if priority:
            self._db.execute("insert or replace into preferred(digest,priority) values(?,?)", (digest, priority))
        else:
            self._db.execute("delete from preferred where digest=?", (digest,))
        self.set_priority(digest, priority)

    def set_priority(self, digest: str, priority: int) -> None:
        self._db.execute("update objects set priority=? where digest=?", (priority, digest))

    # -- space --------------------------------------------------------------------------------------------------

    def used(self) -> int:
        return int(self._db.execute("select bytes from total").fetchone()[0])

    def evict(self, target: int) -> list[str]:
        """Drops entries until the total is at most `target`. Order: low priority first; within it, entries read once go before
        entries read repeatedly (segmented LRU: a one-time scan cannot push out a shard that is used again and again), oldest
        first. Pinned and leased entries are never dropped."""
        self.let_go()
        with self._lock:
            self._flush()
            rows_pins = self._db.execute("select digest, expires from pins").fetchall()
            holds = [(_FOREVER if expires is None else expires, False, i) for i, (_d, expires) in enumerate(rows_pins)]
            pinned = {rows_pins[i][0] for i in protect.kept(int(self._clock()), holds)}
            rows = self._db.execute("select digest,size from objects order by priority, (hits>=2), atime").fetchall()
            entries = [(size, digest in pinned or digest in self._leases) for digest, size in rows]
            dropped = []
            for i in eviction.plan(entries, target):
                if self._delete(rows[i][0]):
                    dropped.append(rows[i][0])
            return dropped

    def let_go(self) -> None:
        for release in self.holders:
            release()

    def _delete(self, digest: str) -> bool:
        """Removes the object; False when another program still has its file open (Windows), which keeps the entry."""
        try:
            self.path_of(digest).unlink(missing_ok=True)
        except PermissionError:
            return False
        self._checked.discard(digest)
        self._forget(digest)
        return True

    def _trim(self, scope: str, target: int) -> bool:
        """Drops the scope's own oldest entries until it holds at most `target`; pinned and open ones stay. The bytes stay in
        the cache while another scope has a right to them."""
        self.let_go()
        self._flush()
        rows_pins = self._db.execute("select digest, expires from pins").fetchall()
        holds = [(_FOREVER if expires is None else expires, False, i) for i, (_d, expires) in enumerate(rows_pins)]
        pinned = {rows_pins[i][0] for i in protect.kept(int(self._clock()), holds)}
        rows = self._db.execute("select o.digest,o.size from objects o join grants g on g.digest=o.digest where g.scope=? "
                                "order by o.priority, (o.hits>=2), o.atime", (scope,)).fetchall()
        entries = [(size, digest in pinned or digest in self._leases) for digest, size in rows]
        for index in eviction.plan(entries, target):
            digest = rows[index][0]
            self._db.execute("delete from grants where scope=? and digest=?", (scope, digest))
            if not self._db.execute("select 1 from grants where digest=?", (digest,)).fetchall():
                self._delete(digest)
        return self.usage(scope) <= target

    # -- upkeep -------------------------------------------------------------------------------------------------

    def verify_all(self, cancelled: Callable[[], bool] | None = None) -> dict[str, Any]:
        """Hashes every entry; damaged ones are quarantined and objects missing from disk are forgotten."""
        report: dict[str, Any] = {"checked": 0, "damaged": [], "missing": []}
        digests = [digest for (digest,) in self._db.execute("select digest from objects").fetchall()]

        def check(digest: str) -> None:
            path = self.path_of(digest)
            try:
                found = _hash_file(path, self.read_block)  # hashed outside the lock, so reads go on meanwhile
            except FileNotFoundError:
                found = None
            with self._lock:
                if not path.is_file():
                    self._forget(digest)
                    report["missing"].append(digest)
                    return
                report["checked"] += 1
                if found == digest:
                    self._checked.add(digest)
                else:
                    self._quarantine(digest, path)
                    report["damaged"].append(digest)

        with ThreadPoolExecutor(self.hash_workers) as pool:
            for start in range(0, len(digests), self.hash_workers):
                if cancelled is not None and cancelled():
                    break
                list(pool.map(check, digests[start:start + self.hash_workers]))
        return report

    def stats(self) -> dict[str, Any]:
        with self._lock:
            count, size = self._db.execute("select count(*), coalesce(sum(size),0) from objects").fetchone()
            return {"objects": count, "bytes": size, "budget": self.budget, "leases": sum(self._leases.values()),
                    "pins": self._db.execute("select count(*) from pins").fetchone()[0],
                    "grants": self._db.execute("select count(*) from grants").fetchone()[0],
                    "quarantined": len(list((self.root / "quarantine").iterdir())), "verify": self.verify}

    def close(self) -> None:
        self.let_go()
        self.holders.clear()
        with self._lock:
            with contextlib.suppress(sqlite3.Error):
                self._flush()
            self._db.close()

    @contextlib.contextmanager
    def reading(self, scope: str, digest: str) -> Iterator[Path | None]:
        lease = self.open(scope, digest)
        try:
            yield lease.path if lease else None
        finally:
            if lease:
                lease.close()
