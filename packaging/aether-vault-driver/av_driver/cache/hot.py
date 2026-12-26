"""Hot copies: one contiguous verified file behind a layered file that is read in full again and again (Performance profile).

A copy is built from verified cached pieces, hashed against the file's own hash, and published by rename only when it matches.
It counts against the cache budget and goes first; removing it loses nothing because the pieces stay in the cache."""
from __future__ import annotations

import contextlib
import hashlib
import os
from pathlib import Path

from av_driver.cache.store import Cache
from av_driver.rules import hotcopy

BLOCK = 1 << 20


class HotCopies:
    def __init__(self, cache: Cache, scope: str, *, enabled: bool = False) -> None:
        self.cache, self.scope, self.enabled = cache, scope, enabled
        self.dir = cache.root / "hot"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._reads: dict[str, int] = {}

    def path(self, file_hash: str) -> Path | None:
        """The verified copy of the file, or None. Whoever may read every piece of it (the caller checks) may read the copy."""
        target = self.dir / file_hash
        return target if target.is_file() else None

    def note_full_read(self, file_hash: str) -> int:
        self._reads[file_hash] = self._reads.get(file_hash, 0) + 1
        return self._reads[file_hash]

    def bytes_used(self) -> int:
        return sum(p.stat().st_size for p in self.dir.iterdir() if p.is_file() and "." not in p.name)

    def build(self, file_hash: str, pieces: list[tuple[str, int]], *, needed: bool = False) -> Path | None:
        """Joins the pieces, in order, into the copy when the profile wants one (or `needed`: the kernel path reads whole files
        only), the budget has room and this scope may read every piece. Returns the path, or None when nothing was built or the joined bytes do not hash to `file_hash`."""
        if not needed and not hotcopy.wanted(self.enabled, self._reads.get(file_hash, 0)):
            return None
        if (existing := self.path(file_hash)) is not None:
            return existing
        total = sum(size for _digest, size in pieces)
        if self.cache.used() + self.bytes_used() + total > self.cache.budget:
            return None
        tmp = self.dir / f"{file_hash}.{os.getpid()}.part"
        hasher = hashlib.sha256()
        leases = []
        try:
            for digest, _size in pieces:
                lease = self.cache.open(self.scope, digest)
                if lease is None:
                    return None
                leases.append(lease)
            with open(tmp, "wb") as out:
                for lease in leases:
                    with open(lease.path, "rb") as source:
                        while block := source.read(BLOCK):
                            hasher.update(block)
                            out.write(block)
                out.flush()
                os.fsync(out.fileno())
            if not hotcopy.visible(True, hasher.hexdigest() == file_hash):
                return None
            os.replace(tmp, self.dir / file_hash)
            return self.dir / file_hash
        finally:
            for lease in leases:
                lease.close()
            with contextlib.suppress(OSError):
                tmp.unlink()

    def drop(self, file_hash: str, pieces_cached: int) -> bool:
        """Removes the copy; refused unless the content is still held elsewhere (`pieces_cached` verified pieces)."""
        target = self.dir / file_hash
        if not hotcopy.may_remove(pieces_cached) or not target.is_file():
            return False
        target.unlink()
        return True

    def drop_all(self) -> int:
        count = 0
        for path in list(self.dir.iterdir()):
            if path.is_file():
                path.unlink(missing_ok=True)
                count += "." not in path.name
        return count
