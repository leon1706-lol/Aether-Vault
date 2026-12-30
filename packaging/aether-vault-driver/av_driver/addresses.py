"""Opening an `av://` address: the pinned version it names and verified reads of its files, without a mount."""
from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

from av_driver.cache.area import open_area
from av_driver.cache.hydrate import source_of
from av_driver.cache.ranged import RangedReader
from av_driver.cache.service import ObjectService
from av_driver.core import config as config_mod
from av_driver.core import state as state_mod
from av_driver.data.gguf import open_gguf
from av_driver.data.safetensors import open_tensors
from av_driver.data.tensorfile import TensorFile
from av_driver.errors import DriverError
from av_driver.fs.host import read_entry, read_entry_into
from av_driver.io.engine import Engine
from av_driver.rules import urls
from av_sdk import storage

BLOCK = 4 << 20
KNOWN_FOR = 60.0  # seconds; a right lasts far longer, and a piece that lost it is simply fetched again


class Version:
    """One pinned version and a verified reader for it. Close it (or use `with`) to end its transfer threads."""

    def __init__(self, repository: Any, scope: str, snapshot: storage.Snapshot | None) -> None:
        config = config_mod.load()
        limits = config_mod.effective_limits(config)
        self.repository, self.snapshot = repository, snapshot
        self.cache, self._close_cache = open_area(uuid.uuid4().hex[:12], budget_bytes=int(limits["disk_cache_gb"] * 2**30),
                                                  verify=config_mod.repeat_check(config)[0],
                                                  min_free_bytes=int(limits.get("min_free_gb", 0) * 2**30))
        objects = source_of(repository)
        self.engine = Engine(objects, self.cache.partial_dir(), workers=config_mod.engine_workers(limits),
                             inflight_bytes=int(limits["inflight_mb"]) << 20)
        self.service = ObjectService(self.cache, self.engine, scope)
        self.ranged = RangedReader(self.service, objects)
        self._known: dict[str, float] = {}  # digest -> until when the right to read it need not be asked about again

    def read(self, entry: storage.FileEntry, offset: int = 0, length: int | None = None) -> bytes:
        offset = max(0, offset)
        length = entry.size if length is None else max(0, length)
        return read_entry(entry, self.service, self.ranged, offset, length, self._touching(entry))

    def read_into(self, entry: storage.FileEntry, offset: int, buffer: Any) -> int:
        """Fills `buffer` (anything writable: a bytearray, an array, pinned memory) with the file from `offset`, and returns
        how many bytes were written, which is fewer than it holds only at the end of the file."""
        view = memoryview(buffer).cast("B")
        return read_entry_into(entry, self.service, self.ranged, max(0, offset), view, self._touching(entry))

    def read_many(self, entry: storage.FileEntry, ranges: Sequence[tuple[int, Any]]) -> int:
        """`read_into` for many (offset, buffer) pairs of one file; returns the bytes written in all."""
        return sum(self.read_into(entry, offset, buffer) for offset, buffer in ranges)

    def _touching(self, entry: storage.FileEntry) -> Callable[[int], None]:
        # Found in a version this caller resolved, so cached bytes need no second download. Only the pieces this read
        # touches: doing it for every piece of the file on every read made a large file slower the larger it was.
        def touched(index: int) -> None:
            piece = entry.pieces[index]
            self._know(piece.digest)
            if piece.blocks:
                self._know(piece.blocks)

        return touched

    def _know(self, digest: str) -> None:
        now = time.monotonic()
        if self._known.get(digest, 0.0) <= now and self.service.know(digest):
            self._known[digest] = now + KNOWN_FOR

    def blocks(self, entry: storage.FileEntry) -> Iterator[bytes]:
        for offset in range(0, entry.size, BLOCK):
            yield self.read(entry, offset, BLOCK)

    def tensors(self, path: str) -> TensorFile:
        assert self.snapshot is not None
        modules = state_mod.load()["modules"]
        if modules and "data" not in modules:
            raise DriverError("module_disabled", "the data module is not enabled: av driver enable data")

        def read(digest: str, size: int, offset: int, length: int) -> bytes:
            self.service.know(digest)
            return self.service.read(digest, size, offset, length)

        def stored(entry: storage.FileEntry) -> object:
            self.service.know(entry.blocks or "")
            return self.ranged.stored_index(entry.hash, entry.size, entry.blocks or "", "gguf")

        def into(digest: str, size: int, offset: int, view: memoryview) -> int:
            self.service.know(digest)
            return self.service.read_into(digest, size, offset, view)

        if path.lower().endswith(".gguf"):
            file = open_gguf(self.snapshot, path, read, stored)
        else:
            file = open_tensors(self.snapshot, path, read)
        file.into = into
        return file

    def close(self) -> None:
        self.engine.close()
        self._close_cache()

    def __enter__(self) -> Version:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def parse(text: str) -> urls.Address:
    address = urls.parse(text)
    if address is None:
        raise DriverError("validation", f"'{text}' is not an av:// address (av://[REMOTE/]PROJECT@REF/PATH[#tensor=NAME] "
                                        "or av://@sha256:DIGEST)")
    return address


def _local(repo: str | None) -> Any | None:
    """The local repository to use: the one given, else the one we are in (None when we are in none)."""
    try:
        return storage.open_repository(repo or ".")
    except storage.StorageError:
        if repo:
            raise
        return None


def _names(repository: Any) -> set[str]:
    return {str(value) for value in (repository.project_id, repository.config.get("project_name"), repository.root.name) if value}


def locate(address: urls.Address, repo: str | None = None) -> str:
    """Where the project of an address is: what `--repo` says, the named remote, this folder's repository, or `origin`."""
    if repo and repo.startswith("remote://"):
        return repo
    if address.remote and not repo:
        return f"remote://{address.remote}/{address.project}"
    local = _local(repo)
    if local is not None and address.project in _names(local):
        return str(local.root)
    if repo:
        raise DriverError("not_found", f"the repository at {repo} is not project '{address.project}'")
    return f"remote://{address.project}"


def _open(spec: str) -> tuple[Any, str]:
    if not spec.startswith("remote://"):
        repository = storage.open_repository(spec)
        return repository, f"local:{repository.root}"
    info = storage.remote_spec(spec)
    remote = storage.open_remote(str(info["url"]), str(info["project"]), info["token"])  # type: ignore[arg-type]
    return remote, storage.reader_scope(str(info["url"]), remote.project_id, info["token"])  # type: ignore[arg-type]


class Opened:
    """What an address names: the version, the file or folder inside it, and the address pinned to the commit or digest."""

    def __init__(self, address: urls.Address, version: Version, entry: storage.FileEntry | None, pinned: str, repo: str) -> None:
        self.address, self.version, self.entry, self.pinned, self.repo = address, version, entry, pinned, repo

    @property
    def path(self) -> str:
        return "/".join(self.address.path)

    def files(self) -> list[storage.FileEntry]:
        """The files at the address: the one it names, or everything under the folder it names."""
        if self.entry is not None:
            return [self.entry]
        assert self.version.snapshot is not None
        prefix = self.path + "/" if self.path else ""
        return [e for p, e in sorted(self.version.snapshot.files.items()) if p.startswith(prefix)]

    def size(self) -> int:
        if self.address.tensor:
            return self.version.tensors(self.path).info(self.address.tensor).size
        return sum(e.size for e in self.files())

    def read(self, offset: int = 0, length: int | None = None) -> bytes:
        if self.entry is None:
            raise DriverError("validation", f"'{self.path or '.'}' is a folder: name one file")
        if self.address.tensor:
            if self.address.digest:
                raise DriverError("validation", "a tensor is named inside a version: av://PROJECT@REF/FILE#tensor=NAME")
            data = self.version.tensors(self.path).get_tensor(self.address.tensor)
            return data[offset:None if length is None else offset + length]
        return self.version.read(self.entry, offset, length)

    def save(self, target: Path) -> int:
        """Writes the file (or tensor) to `target`, which appears only when it is complete."""
        if self.entry is None:
            raise DriverError("validation", f"'{self.path or '.'}' is a folder: name one file")
        partial = target.with_name(target.name + ".av-part")
        written = 0
        try:
            with open(partial, "wb") as out:
                for block in [self.read()] if self.address.tensor else self.version.blocks(self.entry):
                    written += out.write(block)
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)
        return written

    def to_dict(self) -> dict[str, Any]:
        snapshot = self.version.snapshot
        return {"address": self.pinned, "repo": self.repo, "commit": snapshot.commit if snapshot else "",
                "path": self.path, "tensor": self.address.tensor, "digest": self.address.digest,
                "kind": "file" if self.entry is not None else "folder", "size": self.size(), "files": len(self.files())}

    def close(self) -> None:
        self.version.close()

    def __enter__(self) -> Opened:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def _open_digest(address: urls.Address, repo: str | None, ref: str | None) -> Opened:
    """A digest opens only when a version this caller can resolve holds it; otherwise it does not exist for them."""
    missing = DriverError("not_found", "no object with that digest that you may read")
    spec = repo or "."
    try:
        repository, scope = _open(spec)
    except storage.StorageError as error:
        raise missing from error
    entry = None
    if spec.startswith("remote://"):
        snapshot = repository.resolve(ref or "main")
        paths = [p for p, e in snapshot.files.items() if address.digest in {e.hash, *(x.digest for x in e.pieces)}]
    else:
        users = repository.object_users([address.digest])[address.digest]
        paths = [u["path"] for u in users]
        snapshot = repository.resolve(users[0]["commit"]) if users else None
    if snapshot is not None:
        for path in paths:
            found = snapshot.files.get(path)
            if found is None:
                continue
            piece = next((p for p in found.pieces if p.digest == address.digest), None)
            if piece is not None:
                entry = storage.FileEntry(found.path, piece.size, piece.digest, found.type, "whole",
                                          (storage.Piece(piece.digest, 0, piece.size),))
            elif found.hash == address.digest:
                entry = found
            if entry is not None:
                break
    if urls.answer(True, entry is not None) != "found":
        raise missing
    return Opened(address, Version(repository, scope, snapshot), entry, urls.render(address), spec)


def select(snapshot: storage.Snapshot, address: urls.Address) -> storage.FileEntry | None:
    """The file the address names, None when it names a folder of the version."""
    path = "/".join(address.path)
    entry = snapshot.files.get(path)
    if entry is None and path and not any(p.startswith(path + "/") for p in snapshot.files):
        raise DriverError("not_found", f"{snapshot.commit[:12]} has no '{path}'")
    if address.tensor and entry is None:
        raise DriverError("validation", "a tensor is named inside one file: av://PROJECT@REF/FILE#tensor=NAME")
    return entry


def open_address(text: str, *, repo: str | None = None, ref: str | None = None, require_pinned: bool = False) -> Opened:
    address = parse(text)
    if require_pinned and not urls.pinned(address):
        raise DriverError("validation", f"'{address.ref}' can move: with --require-pinned name a full commit hash or a digest")
    if address.digest:
        return _open_digest(address, repo, ref)
    spec = locate(address, repo)
    repository, scope = _open(spec)
    snapshot = repository.resolve(address.ref)
    entry = select(snapshot, address)
    pinned = urls.render(urls.Address(remote=address.remote, project=address.project, ref=snapshot.commit, path=address.path,
                                      tensor=address.tensor))
    return Opened(address, Version(repository, scope, snapshot), entry, pinned, spec)
