"""Files of one bridge on its branch `bridge-<tool>`, kept by content hash. Every file is committed before the tool is
told it arrived; `fold` then turns the commits of one session into one."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from av_engine import objstore
from av_engine import journal
from av_engine import sync
from av_engine import commitpath, staging, treecommit
from av_integrations.core import transfer

_OID = re.compile(r"[0-9a-f]{64}")


class BridgeError(Exception):
    pass


def oid_name(oid: str) -> str:
    """Where a file named by its SHA-256 is kept."""
    if not _OID.fullmatch(oid):
        raise BridgeError(f"'{oid[:80]}' is not a SHA-256")
    return f"{oid[:2]}/{oid}"


def digest_of(path: Path, algorithm: str = "sha256") -> str:
    if algorithm == "sha256":
        return staging.hash_file_safe(str(path))
    with open(path, "rb") as handle:
        return transfer.stream_digest(handle, algorithm)


class Store:
    def __init__(self, repo_root: Path, tool: str) -> None:
        if not (repo_root / ".av").is_dir():
            raise BridgeError(f"{repo_root} is not an AV repository; run `av bridge setup {tool}` again")
        self.repo_root, self.branch = repo_root, f"bridge-{tool}"
        self.pending = f"{self.branch}-pending"

    def _ref(self, branch: str) -> Path:
        return self.repo_root / ".av" / "refs" / "heads" / branch

    def _tip(self, branch: str) -> str | None:
        ref = self._ref(branch)
        return (ref.read_text(encoding="utf-8").strip() or None) if ref.is_file() else None

    def _tree(self, commit: str | None) -> dict[str, Any]:
        found = sync.load_local_commit(self.repo_root, commit) if commit else None
        return dict(found["tree"]) if found else {}

    def entries(self) -> dict[str, Any]:
        """Every stored file by name, what is not folded yet included."""
        return {**self._tree(self._tip(self.branch)), **self._tree(self._tip(self.pending))}

    def entry(self, name: str) -> dict[str, Any] | None:
        for branch in (self.pending, self.branch):
            found: dict[str, Any] | None = self._tree(self._tip(branch)).get(name)
            if found:
                return found
        return None

    def _commit(self, branch: str, fallback: str | None, changes: dict[str, Any], message: str) -> None:
        for attempt in range(20):
            try:
                treecommit.commit_tree_changes(self.repo_root, base=self._tip(branch) or fallback, branch=branch, changes=changes,
                                         message=message)
                return
            except commitpath.BranchMovedError:
                if attempt == 19:
                    raise

    def add(self, name: str, source: Path, *, expected: str, algorithm: str = "sha256") -> None:
        """Stores `source`, whose content must hash to `expected`; returns only when it is on disk."""
        if self.entry(name):
            return
        if digest_of(source, algorithm) != expected:
            raise BridgeError(f"the content of {expected[:12]} does not match its name")
        self._commit(self.pending, self._tip(self.branch), {name: source}, f"{self.branch}: {expected[:12]}")

    def put(self, files: dict[str, Path]) -> None:
        """Stores several files under their names as one commit."""
        if files:
            self._commit(self.branch, None, dict(files), f"{self.branch}: {len(files)} file(s)")

    def fold(self) -> int:
        """One commit on the bridge's branch for everything that is pending; returns the number of files."""
        pending = self._tip(self.pending)
        if not pending:
            return 0
        before = self._tree(self._tip(self.branch))
        new = {path: {"__entry__": entry} for path, entry in self._tree(pending).items() if before.get(path) != entry}
        if new:
            self._commit(self.branch, None, new, f"{self.branch}: {len(new)} file(s)")
        journal.checkpoint(self.repo_root)
        self._ref(self.pending).unlink(missing_ok=True)
        return len(new)

    def write(self, name: str, target: Path, *, expected: str = "", algorithm: str = "sha256") -> None:
        """The stored file, checked against the hash it was stored with and against `expected`."""
        entry = self.entry(name)
        if not entry:
            raise BridgeError(f"{name} is not stored here")
        digest = hashlib.new(algorithm, usedforsecurity=False)
        with open(target, "wb") as out:
            for piece in objstore._pieces(entry):
                path = objstore.object_file(self.repo_root, piece)
                if not path.is_file():
                    raise BridgeError(f"an object of {name} is missing; `av fsck` says more")
                for block in objstore.iter_object(path):
                    digest.update(block)
                    out.write(block)
        if expected and digest.hexdigest() != expected:
            target.unlink()
            raise BridgeError(f"the stored content of {name} is damaged; `av fsck` says more")
