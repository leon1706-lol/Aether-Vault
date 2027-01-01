"""The storage contract (version 1.0): the only part of Aether Vault that AV Driver and other system-level readers import.

A thin typed facade over the repository, object store and registry client, so that a reader never depends on
internal modules. It is read-only except for `ObjectSource.put`; commits still go through the single commit writer.

Rules for callers
* Commits, refs and objects are immutable. The contract never holds the repository lock while data is served, and
  `gc --local` never deletes an object that a commit still names, so a mounted commit stays readable.
* Every failure is a `StorageError` carrying a published `code` and a `reason`; none of them is a bare OSError.
* Bytes are trusted only after they were hashed: `ObjectSource.fetch` and `verify_file` check, nothing else does.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Mapping, Sequence

from av_engine import fsutil
from av_engine import pathsafe
from av_engine import gguf_header
from av_engine import repoformat
from av_engine import objstore
from av_engine import integrity
from av_engine import refs
from av_engine.exceptions import AetherVaultException
from av_core import codec as objcodec

from .exceptions import SDKError, error_from_code

CONTRACT_VERSION = (1, 0)
HASH_BLOCK = 1 << 20
ENTRY_KINDS = ("whole", "layered", "chunked")


class StorageError(SDKError):
    """A contract failure. `.code` is one of the published error codes, `.reason` a stable machine-readable cause."""

    reason: str = ""
    retry_after: float = 0.0  # seconds the registry asked to be left alone

    def __init__(self, code: str, message: str, reason: str = "") -> None:
        super().__init__(code, message)
        self.reason = reason or code


def _fail(code: str, message: str, reason: str = "") -> StorageError:
    error = error_from_code(code, message)
    out = StorageError(error.code, message, reason)
    out.exit_code = error.exit_code  # type: ignore[misc]
    return out


class CancelToken:
    """Cooperative cancellation shared by a caller and the code it started."""

    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def check(self) -> None:
        if self._event.is_set():
            raise _fail("validation", "the operation was cancelled", "cancelled")


@dataclass(frozen=True)
class Piece:
    """One verifiable part of a file: a layer, a chunk, or the whole file."""

    digest: str
    offset: int
    size: int
    name: str = ""
    blocks: str | None = None  # digest of this layer's own checksum list


@dataclass(frozen=True)
class FileEntry:
    path: str
    size: int
    hash: str
    type: str
    kind: str
    pieces: tuple[Piece, ...]
    blocks: str | None = None  # digest of the checksum-list object, when the commit has one

    def piece_at(self, offset: int) -> Piece | None:
        for piece in self.pieces:
            if piece.offset <= offset < piece.offset + piece.size:
                return piece
        return None


@dataclass(frozen=True)
class Snapshot:
    """A commit, resolved once. Nothing about it changes afterwards."""

    commit: str
    requested: str
    timestamp: float
    files: Mapping[str, FileEntry] = field(default_factory=dict)
    verified: bool = True  # False: the commit's own hash could not be recomputed (a registry row without its payload)
    parents: tuple[str, ...] = ()

    def entry(self, path: str) -> FileEntry | None:
        return self.files.get(path)


def cover_problem(size: int, spans: Sequence[tuple[int, int]]) -> str | None:
    """Why `spans` (offset, size) do not cover a file of `size` bytes exactly once, or None. Each span must start where
    the previous one ended; a gap is reported before a wrong total. (Lean model: `DriverSnapshot`.)"""
    expected = 0
    for offset, span in spans:
        if offset != expected:
            return "piece_gap"
        expected += span
    return None if expected == size else "piece_sum"


def gguf_type_name(kind: int) -> str:
    return gguf_header.type_name(kind)


def gguf_data_bytes(kind: int, shape: list[int]) -> int | None:
    """Bytes of a GGUF tensor's data; None for a type this build does not know."""
    return gguf_header.data_bytes(kind, shape)


def gguf_tensors(header: bytes) -> tuple[int, list[tuple[str, str, tuple[int, ...], int, int | None]]]:
    """(data start, [(name, type, shape, offset in the file, bytes or None when the type's size is unknown)]) of a GGUF
    header; `integrity_failed` when it is incomplete or broken."""
    try:
        end, alignment, found = gguf_header.layout(header)
        if alignment <= 0 or alignment & (alignment - 1):
            raise ValueError("GGUF alignment is not a power of two")
    except ValueError as exc:  # UnicodeDecodeError is one too
        raise _fail("integrity_failed", f"not a readable GGUF header: {exc}", "bad_header") from exc
    start = (end + alignment - 1) // alignment * alignment
    return start, [(name, gguf_header.type_name(kind), tuple(shape), start + offset, gguf_header.data_bytes(kind, shape))
                   for name, kind, shape, offset in found]


def _fetch_from_registry(root: Path, digest: str, target: Path) -> bool:
    from av_engine import sync
    from av_engine import repo as engine_repo
    from av_engine.client import VaultClient

    try:
        url, token = engine_repo.resolve_remote(root)
        if not url:
            return False
        sync._download_and_pack(VaultClient(url, token), root, digest)
    except Exception:  # offline, refused, or no registry at all: the object stays lost until a later pass
        return False
    if target.is_file() and integrity.object_is_sound(root, digest, target):
        return True
    target.unlink(missing_ok=True)
    return False


def safe_paths(paths: Iterable[str]) -> None:
    """Refuses the whole list when one name would leave the folder it is written into."""
    try:
        pathsafe.validate_tree_paths(paths)
    except Exception as exc:
        raise _fail("integrity_failed", str(exc), "bad_path") from exc


def check_transport(url: str, credential: str | None = "credential") -> None:
    """Refuses to send a credential over plain HTTP to another computer."""
    from av_engine import transport

    reason = transport.refusal(url) if credential else None
    if reason:
        raise _fail("auth_failed", reason, "insecure_transport")


def allow_insecure(url: str) -> None:
    """An administrator's decision that this registry may get credentials over plain HTTP, for this process."""
    from av_engine import transport

    transport.allow(url)


def reader_scope(url: str, project_id: str, token: str | None) -> str:
    """Names who is reading a registry, so a cache never hands one credential's data to another. The name is stored on disk:
    it is derived with a deliberately slow function, so it gives nothing away about the credential."""
    digest = hashlib.scrypt((token or "").encode(), salt=f"av-reader|{url}|{project_id}".encode(), n=2**14, r=8, p=1, dklen=12)
    return f"remote:{digest.hex()}"


def remote_spec(spec: str, repo_root: str | os.PathLike[str] | None = None) -> dict[str, object]:
    """For `remote://[REMOTE/]NAME`: {kind, url, project, token} as the remotes and credentials of the repository at
    `repo_root` (default: the one around the working folder) give it."""
    from av_cli import driver_repo

    found = driver_repo.remote_spec(spec, None if repo_root is None else Path(repo_root))
    if found is None:
        raise _fail("validation", f"'{spec}' is not a remote:// address", "bad_remote")
    return found


def sign_document(document: Mapping[str, object], root: str | os.PathLike[str]) -> dict[str, object] | None:
    """A signature over `document` with the repository's signing key, or None when it has none (signing is opt-in)."""
    from av_engine import casobj

    signature = casobj.sign_object(dict(document), Path(root))
    return None if signature is None else dict(signature)


def verify_document(document: Mapping[str, object]) -> tuple[bool, str]:
    """(valid, reason) for a document carrying a `signature` made by `sign_document`."""
    from av_engine import casobj

    ok, reason = casobj.verify_object(dict(document))
    return bool(ok), str(reason)


def hardware_facts() -> dict[str, Any]:
    """What `av hardware show` reports: system, processor, memory, graphics card, tools."""
    from av_cli import machine

    return dict(machine.detect_hardware())


def available_memory_mb() -> float | None:
    """RAM the system could hand out now without swapping; None when it cannot be asked."""
    from av_engine import sysres

    value = sysres.available_mb()
    return None if value is None else float(value)


def ungroup_backends() -> list[str]:
    """The byte-ungrouping kernels of this build that run on this processor, the portable one first."""
    try:
        import aether_core  # type: ignore[import-not-found]
    except ImportError:
        return ["python"]
    found = ["scalar"]
    for name in ("sse2", "avx2", "neon"):
        try:
            aether_core.ungroup(b"abcd", 2, name)
        except ValueError:
            continue
        found.append(name)
    return found


def prefer_ungroup(backend: str) -> None:
    """The kernel compressed objects are decoded with from now on in this process; an unknown one keeps the automatic choice."""
    objcodec.PREFERRED_UNGROUP = backend if backend in ungroup_backends() and backend != "python" else "auto"


def ungroup(block: bytes, stride: int, backend: str = "auto") -> bytes:
    """The inverse of the compressed-object byte grouping, with a chosen kernel."""
    if backend == "python" or (backend == "auto" and ungroup_backends() == ["python"]):
        return bytes(objcodec.ungroup(block, stride))
    import aether_core

    return bytes(aether_core.ungroup(block, stride, backend))


def pieces_of(path: str, entry: Mapping[str, object]) -> tuple[str, tuple[Piece, ...]]:
    """(kind, pieces) of one tree entry, with the contiguity checks. Raises `integrity_failed` on any gap, overlap
    or a total that is not the file's size.

    Layers carry no offsets (they are the running sum in list order, the first being the header); chunks carry them
    and are sorted here."""
    size = entry.get("size")
    digest = entry.get("hash")
    if not isinstance(size, int) or isinstance(size, bool) or size < 0 or not isinstance(digest, str):
        raise _fail("integrity_failed", f"'{path}' has no valid size or hash", "bad_entry")
    layers = entry.get("layers")
    chunks = entry.get("chunks")
    if layers and chunks:
        raise _fail("integrity_failed", f"'{path}' lists both layers and chunks", "bad_entry")
    if layers:
        out = []
        offset = 0
        for i, (piece_hash, piece_size, _, name, listed) in enumerate(_rows(path, layers)):
            out.append(Piece(piece_hash, offset, piece_size, name or ("__header__" if i == 0 else ""), listed))
            offset += piece_size
        kind = "layered"
    elif chunks:
        out = [Piece(h, o, s) for h, s, o, _, _ in sorted(_rows(path, chunks, offsets=True), key=lambda r: r[2])]
        kind = "chunked"
    else:
        return "whole", (Piece(digest, 0, size),)
    problem = cover_problem(size, [(p.offset, p.size) for p in out])
    if problem == "piece_gap":
        raise _fail("integrity_failed", f"'{path}' pieces leave a gap or overlap", problem)
    if problem == "piece_sum":
        raise _fail("integrity_failed", f"'{path}' pieces do not add up to the file's {size} bytes", problem)
    return kind, tuple(out)


def _rows(path: str, rows: object, offsets: bool = False) -> list[tuple[str, int, int, str, str | None]]:
    """(hash, size, offset, name, checksum list) of each piece row, validated."""
    if not isinstance(rows, list):
        raise _fail("integrity_failed", f"'{path}' has a malformed piece list", "bad_entry")
    out = []
    for row in rows:
        piece_hash = row.get("hash") if isinstance(row, dict) else None
        size = row.get("size") if isinstance(row, dict) else None
        offset = row.get("offset", 0) if isinstance(row, dict) else None
        name = row.get("name") if isinstance(row, dict) else None
        if not isinstance(piece_hash, str) or not _count(size) or (offsets and not _count(row.get("offset"))):
            raise _fail("integrity_failed", f"'{path}' has a malformed piece entry", "bad_entry")
        listed = row.get("blocks")
        out.append((piece_hash, int(size), int(offset or 0), name if isinstance(name, str) else "",  # type: ignore[arg-type]
                    listed if isinstance(listed, str) else None))
    return out


def _count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def workload_may_read(url: str, credential: str, commit: str, digest: str) -> bool:
    """Whether the registry at `url` lets this workload credential read the object `digest` of `commit`. Anything but a
    clear yes is a no."""
    import requests

    _check_digest(digest)
    if not credential.startswith("avw_"):
        return False
    try:
        check_transport(url, credential)
        answer = requests.head(f"{url.rstrip('/')}/api/objects/{digest}", timeout=10, allow_redirects=False,
                               headers={"Authorization": f"Bearer {credential}", "X-AV-Commit": commit})
    except Exception:
        return False
    return answer.status_code == 200


def data_sources() -> Any:
    """The sources of data that is not in a repository (folders, S3, Azure, GCS, HTTP): `av_integrations.remotes_io`."""
    from av_integrations import remotes_io

    return remotes_io


def fabric_authority() -> Any:
    """What a cache fabric's authority does: certificates and grants (`av_sdk.fabric`)."""
    from av_sdk import fabric

    return fabric


def fabric_registry(url: str, token: str | None, path: str, body: Mapping[str, Any] | None = None, method: str = "POST",
                    params: Mapping[str, str] | None = None) -> Any:
    """A call to the registry's fabric routes, and to nothing else there."""
    import requests

    if not path.startswith("/api/fabric/") or ".." in path:
        raise _fail("validation", f"'{path}' is not a fabric route", "bad_route")
    check_transport(url, token)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        answer = requests.request(method, url.rstrip("/") + path, json=None if body is None else dict(body), headers=headers,
                                  params=params, timeout=30, allow_redirects=False)
    except requests.RequestException as exc:
        raise _fail("unreachable_queued", f"the registry {url} cannot be asked: {exc}", "offline") from exc
    if answer.status_code in (401, 403):
        raise _fail("auth_failed", "the registry refused this credential for the fabric", "access_denied")
    if answer.status_code >= 300:
        raise _fail("validation", f"the registry refused: {answer.text[:200]}", "bad_request")
    return answer.json()


def snapshot_from_commit(commit: Mapping[str, object], requested: str, verified: bool = True) -> Snapshot:
    """The contract's view of a commit dict, from a local file or a registry row. Refuses legacy and unsafe trees."""
    tree = commit.get("tree")
    if not isinstance(tree, dict):
        raise _fail("integrity_failed", "the commit has no tree", "bad_commit")
    if "code" in tree or "artifacts" in tree:
        raise _fail("format_unsupported", "this commit uses the old code/artifacts tree layout, which the driver does not read",
                    "legacy_tree")
    try:
        pathsafe.validate_tree_paths(list(tree))
    except AetherVaultException as exc:
        raise _fail("integrity_failed", f"the commit names an unsafe path: {exc}", "unsafe_path") from exc
    files = {}
    for path, raw in tree.items():
        if not isinstance(raw, dict):
            raise _fail("integrity_failed", f"'{path}' is not a file entry", "bad_entry")
        kind, pieces = pieces_of(path, raw)
        blocks = raw.get("blocks")
        files[path] = FileEntry(path, raw["size"], raw["hash"], str(raw.get("type", "")), kind, pieces,
                                blocks if isinstance(blocks, str) else None)
    parents = commit.get("parents")
    ts = _epoch(commit.get("timestamp"))
    return Snapshot(
        commit=str(commit["hash"]), requested=requested, timestamp=ts,
        files=files, verified=verified,
        parents=tuple(p for p in parents if isinstance(p, str)) if isinstance(parents, list) else (),
    )


def _epoch(value: object) -> float:
    """Commit time as seconds since the epoch; 0.0 when the commit carries none or an unreadable one."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        try:
            when = datetime.fromisoformat(value)
        except ValueError:
            return 0.0
        return (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp()
    return 0.0


def verify_file(path: Path, digest: str, cancel: CancelToken | None = None) -> bool:
    """True when the bytes of `path` hash to `digest`."""
    try:
        import aether_core  # type: ignore[import-not-found]

        fast = getattr(aether_core, "hash_file", None)
    except ImportError:
        fast = None
    if fast is not None and cancel is None:
        try:
            return bool(fast(str(path)) == digest)
        except (OSError, ValueError, RuntimeError):  # the native module raises RuntimeError for a missing file
            return False
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            while block := fh.read(HASH_BLOCK):
                if cancel is not None:
                    cancel.check()
                h.update(block)
    except OSError:
        return False
    return h.hexdigest() == digest


@dataclass(frozen=True)
class Capabilities:
    """What one object source can do. A caller picks a fallback when a capability is absent."""

    range_reads: bool
    batch_download: bool
    resume: bool
    compressed_objects: bool
    local: bool


class ObjectSource:
    """Access to the bytes of objects by digest. Local and remote sources share this interface."""

    def capabilities(self) -> Capabilities:
        raise _fail("validation", "this object source has no capabilities", "unsupported")

    def has(self, digest: str) -> bool:
        raise _fail("validation", "this object source has no has", "unsupported")

    def read(self, digest: str, start: int = 0, end: int | None = None, cancel: CancelToken | None = None) -> Iterator[bytes]:
        """Raw bytes of the object between `start` and `end` (exclusive; None = to the end), unverified."""
        raise _fail("validation", "this object source has no read", "unsupported")

    def fetch(self, digest: str, dest: Path, *, cancel: CancelToken | None = None,
              progress: Callable[[int], None] | None = None) -> Path:
        """Writes the whole object to `dest`, verified. Nothing wrong is ever published at `dest`."""
        raise _fail("validation", "this object source has no fetch", "unsupported")


class LocalObjects(ObjectSource):
    """The object store of a local repository (`.av/objects`)."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def capabilities(self) -> Capabilities:
        return Capabilities(range_reads=True, batch_download=False, resume=False, compressed_objects=True, local=True)

    def local_path(self, digest: str) -> Path:
        _check_digest(digest)
        return objstore.object_file(self.root, digest)

    def has(self, digest: str) -> bool:
        return self.local_path(digest).is_file()

    def raw_path_or_none(self, digest: str) -> Path | None:
        """The object file when it holds the raw bytes as they are, so it can be read at any offset. None when it
        is missing or stored compressed (`avz1`), which has no random access."""
        path = self.local_path(digest)
        if not path.is_file() or objcodec.is_encoded(path):
            return None
        return path

    def read(self, digest: str, start: int = 0, end: int | None = None, cancel: CancelToken | None = None) -> Iterator[bytes]:
        if start < 0 or (end is not None and end < start):
            raise _fail("validation", f"bad byte range {start}-{end}", "bad_range")
        path = self.local_path(digest)
        if not path.is_file():
            raise _fail("validation", f"object {digest[:12]} is not in this repository", "not_found")
        raw = self.raw_path_or_none(digest)
        if raw is not None:
            yield from _guarded(_read_range(raw, start, end), cancel)
            return
        yield from _guarded(objstore.iter_range(path, start, end), cancel)

    def fetch(self, digest: str, dest: Path, *, cancel: CancelToken | None = None,
              progress: Callable[[int], None] | None = None) -> Path:
        part = dest.with_name(dest.name + f".part.{os.getpid()}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        h = hashlib.sha256()
        done = 0
        try:
            with open(part, "wb") as out:
                for block in self.read(digest, cancel=cancel):
                    h.update(block)
                    out.write(block)
                    done += len(block)
                    if progress is not None:
                        progress(done)
            if h.hexdigest() != digest:
                raise _fail("integrity_failed", f"object {digest[:12]} does not match its hash", "hash_mismatch")
            part.replace(dest)
        finally:
            part.unlink(missing_ok=True)
        return dest

    def put(self, digest: str, data: bytes) -> bool:
        """Stores `data` as the object `digest`; False when it was already there. Refuses bytes of another hash."""
        _check_digest(digest)
        if hashlib.sha256(data).hexdigest() != digest:
            raise _fail("integrity_failed", "the bytes do not match the digest", "hash_mismatch")
        target = objstore.object_file(self.root, digest)
        if target.is_file():
            return False
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + f".tmp.{os.getpid()}.{threading.get_ident()}")
        try:
            tmp.write_bytes(data)
            tmp.replace(target)
        finally:
            tmp.unlink(missing_ok=True)
        return True


def _guarded(blocks: Iterator[bytes], cancel: CancelToken | None) -> Iterator[bytes]:
    """Passes `blocks` through, checking the token before each block and once more when they run out, so a cancel that
    arrives with the last block is still reported."""
    for block in blocks:
        if cancel is not None:
            cancel.check()
        yield block
    if cancel is not None:
        cancel.check()


def _check_digest(digest: str) -> None:
    if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        raise _fail("validation", "an object digest is 64 lowercase hex characters", "bad_digest")


def _read_range(path: Path, start: int, end: int | None) -> Iterator[bytes]:
    with open(path, "rb") as fh:
        fh.seek(start)
        left = None if end is None else end - start
        while left is None or left > 0:
            block = fh.read(HASH_BLOCK if left is None else min(HASH_BLOCK, left))
            if not block:
                return
            if left is not None:
                left -= len(block)
            yield block


@dataclass(frozen=True)
class Followed:
    online: bool
    local: str | None
    remote: str | None


@dataclass(frozen=True)
class Reconciled:
    branch: str  # where our changes are now
    tip: str | None
    conflict: bool


class Repository:
    """An opened local repository. Holds no lock and no open files."""

    def __init__(self, root: Path, config: dict[str, object]) -> None:
        self.root = root
        self.config = config
        self.objects = LocalObjects(root)

    @property
    def project_id(self) -> str:
        return str(self.config.get("project_id", ""))

    @property
    def format_problem(self) -> str | None:
        """Why a newer repository cannot be written by this av, or None. Reading is always allowed."""
        return repoformat.problem(self.config)

    def commit_digests(self, commit: str) -> frozenset[str]:
        """Every object one commit holds: files, layers, chunks and checksum lists. Empty when this repository has no
        such commit or cannot read it."""
        if not _is_full_hash(commit):
            return frozenset()
        try:
            data = json.loads((self.root / ".av" / "commits" / f"{commit}.json").read_bytes())
            snapshot = snapshot_from_commit(data, commit, verified=False)
        except (OSError, ValueError, AttributeError, StorageError):
            return frozenset()
        found: set[str] = set()
        for entry in snapshot.files.values():
            found.update(piece.digest for piece in entry.pieces)
            found.update(piece.blocks for piece in entry.pieces if piece.blocks)
            if entry.blocks:
                found.add(entry.blocks)
        return frozenset(found)

    def committed_digests(self) -> frozenset[str]:
        """Every object a commit of this repository holds."""
        found: set[str] = set()
        for path in (self.root / ".av" / "commits").glob("*.json"):
            found.update(self.commit_digests(path.stem))
        return frozenset(found)

    def check_objects(self) -> Iterator[tuple[str, bool]]:
        """(digest, sound) for every stored object, one at a time, so a caller can pause between them."""
        for digest, path in integrity.stored_objects(self.root):
            yield digest, integrity.object_is_sound(self.root, digest, path)

    def object_users(self, digests: list[str]) -> dict[str, list[dict[str, str]]]:
        """digest -> the commits and files that need it."""
        wanted = set(digests)
        found: dict[str, list[dict[str, str]]] = {d: [] for d in wanted}
        folder = self.root / ".av" / "commits"
        for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
            commit = integrity.commit_state(path)[1] or {}
            for name, ids in integrity.tree_entries(commit.get("tree") or {}):
                for digest in wanted.intersection(ids):
                    found[digest].append({"commit": path.stem, "path": name})
        return found

    def repair_object(self, digest: str, spares: list[Path] | None = None) -> bool:
        """Replaces a damaged object by a sound copy: one of `spares`, else the registry's. The damaged file is moved to
        `.av/quarantine`, never deleted. False when no sound copy was found; a sound object is left alone."""
        _check_digest(digest)
        target = objstore.object_file(self.root, digest)
        if target.is_file() and integrity.object_is_sound(self.root, digest, target):
            return True
        aside = self.root / ".av" / "quarantine"
        if target.is_file():
            aside.mkdir(parents=True, exist_ok=True)
            os.replace(target, aside / f"{digest}.{int(time.time())}")
        for spare in spares or []:
            if spare.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(spare, target)
                if integrity.object_is_sound(self.root, digest, target):
                    return True
                target.unlink()
        return _fetch_from_registry(self.root, digest, target)

    def commit_of(self, ref: str) -> str:
        """The commit `ref` names, without reading it."""
        try:
            return refs.resolve_rev(self.root, ref)
        except AetherVaultException as exc:
            raise _fail("validation", str(exc), "unknown_revision") from exc

    def has_commit(self, commit: str) -> bool:
        try:
            return fsutil.find_commit_file(self.root, commit).is_file()
        except (FileNotFoundError, AetherVaultException):
            return False

    def resolve(self, ref: str) -> Snapshot:
        """The commit `ref` names (branch, tag, hash, prefix, `HEAD~2`...), read once and pinned."""
        commit_hash = self.commit_of(ref)
        try:
            path = fsutil.find_commit_file(self.root, commit_hash)
        except (FileNotFoundError, AetherVaultException) as exc:
            raise _fail("validation", f"commit {commit_hash[:12]} is not in this repository", "unknown_revision") from exc
        state, commit = integrity.commit_state(path)
        if state == "corrupt" or commit is None:
            raise _fail("integrity_failed", f"commit {commit_hash[:12]} does not match its hash", "commit_corrupt")
        return snapshot_from_commit(commit, ref, verified=state == "ok")

    def branches(self) -> dict[str, str]:
        """Branch name -> its newest commit."""
        return {name: tip for name, tip in refs.list_branches(self.root).items() if _is_full_hash(tip)}

    def current_branch(self) -> str | None:
        """The checked-out branch, None when HEAD names a commit."""
        return refs.head_state(self.root)[0]

    def writable_paths(self, improver_id: str) -> list[str]:
        """The path patterns the improver's tool manifest lets its jobs write to; none when it has no manifest."""
        from av_cli.sandbox.manifest import load_manifest

        return [str(p) for p in load_manifest(self.root if isinstance(self.root, Path) else Path(self.root), improver_id)
                .get("writable_paths") or []]

    def frozen(self) -> tuple[bool, str]:
        """(True, reason) while the project is frozen (`av freeze on`): nothing should be committed by itself then."""
        from av_cli import cmd_freeze

        frozen, reason = cmd_freeze.project_frozen(self.root)
        return bool(frozen), str(reason or "")

    # -- the registry's copy of a branch (write-back) ------------------------------------------------------

    def follow(self, branch: str) -> Followed:
        """Asks the registry where `branch` is, fetches the commits this repository lacks, and moves the local branch forward
        when the registry is simply ahead. Nothing local is ever overwritten."""
        from av_engine import sync
        from av_engine import repo as engine_repo
        from av_engine.client import VaultClient

        local = self.branches().get(branch)
        try:
            client = VaultClient(*engine_repo.resolve_remote(self.root))
            if not client.server_available():
                return Followed(False, local, None)
            remote = client.get_ref(f"{self.project_id}/{branch}")
            waiting = [remote] if remote else []
            while waiting:
                current = waiting.pop()
                if not _is_full_hash(current):
                    raise _fail("integrity_failed", f"the registry names no commit for {branch}", "bad_ref")
                if sync.load_local_commit(self.root, current) is None:
                    row = client.get_commit(current)
                    if row is None:
                        return Followed(False, local, None)
                    commit = sync.normalize_commit_row(row)
                    sync.write_fetched_commit(self.root, commit)
                    waiting.extend(commit.get("parents") or [])
        except StorageError:
            raise
        except Exception as exc:
            raise _remote_error(exc) from exc
        if remote and remote != local and (local is None or sync.is_ancestor(
                lambda h: sync.load_local_commit(self.root, h), local, remote)):
            self._point(branch, remote)
            local = remote
        return Followed(True, local, remote)

    def _point(self, branch: str, commit: str) -> None:
        from av_engine.fsutil import RepoLock

        with RepoLock(self.root):
            refs.write_ref(self.root, f"refs/heads/{branch}", commit, "write-back")

    def driver_policy(self) -> dict[str, object]:
        """The company rules of the registry this repository pushes to; empty without one. Raises when it can't be asked."""
        from av_engine import repo as engine_repo
        from av_engine.client import VaultClient

        if engine_repo.configured_remote(engine_repo.load_config(self.root)) is None:
            return {}
        return _driver_policy(VaultClient(*engine_repo.resolve_remote(self.root)))

    def queued(self) -> set[str]:
        """Commits the registry doesn't have yet."""
        from av_engine import pending

        return {str(e["commit_hash"]) for e in pending.load_pending_push(self.root) if not e.get("remote")}

    def push_queued(self) -> set[str]:
        """Sends what is queued, oldest first, and returns what is still waiting."""
        from av_engine import pending, repo as engine_repo
        from av_engine.client import VaultClient

        try:
            pending.flush_pending_push(self.root, VaultClient(*engine_repo.resolve_remote(self.root)))
        except Exception as exc:
            raise _remote_error(exc) from exc
        return self.queued()

    def point_new_branch(self, branch: str, commit: str) -> None:
        """A branch that doesn't exist yet, at `commit`."""
        if branch in self.branches():
            raise _fail("validation", f"branch '{branch}' exists", "branch_exists")
        self._point(branch, commit)

    def added_bytes(self, commit: str) -> int:
        """The size of the files `commit` added or changed."""
        from av_engine import sync

        data = sync.load_local_commit(self.root, commit) or {}
        before = self._tree(next(iter(data.get("parents") or []), None))
        return sum(int(e.get("size") or 0) for p, e in (data.get("tree") or {}).items() if before.get(p) != e)

    def changed_paths(self, base: str | None, commit: str) -> set[str]:
        """The paths that differ between two local commits."""
        before, after = self._tree(base), self._tree(commit)
        return {p for p in set(before) | set(after) if before.get(p) != after.get(p)}

    def _tree(self, commit: str | None) -> dict[str, Any]:
        from av_engine import sync

        data = sync.load_local_commit(self.root, commit) if commit else None
        if commit and data is None:
            raise _fail("validation", f"commit {commit[:12]} is not in this repository", "unknown_revision")
        return dict((data or {}).get("tree") or {})

    def reconcile(self, branch: str, remote: str, aside: str, message: str) -> Reconciled:
        """For a branch that moved both here (not sent yet) and on the registry. Changes to different files: ours are
        replayed on top of the registry's. The same file on both sides: ours go to the branch `aside` as they are, and
        `branch` follows the registry. Both sides are kept either way."""
        from av_engine import merge
        from av_engine import sync
        from av_engine import pending

        def load(commit: str) -> dict[str, Any] | None:
            return sync.load_local_commit(self.root, commit)

        local = self.branches().get(branch)
        if local is None or sync.is_ancestor(load, remote, local):
            return Reconciled(branch, local, False)
        common = merge.find_merge_base(load, local, remote)
        ours = self.changed_paths(common, local)
        theirs = self.changed_paths(common, remote)
        mine: set[str] = set()
        waiting = [local]
        while waiting:
            current = waiting.pop()
            if current != common and current not in mine and not sync.is_ancestor(load, current, remote):
                mine.add(current)
                waiting.extend((load(current) or {}).get("parents") or [])
        entries = [e for e in pending.load_pending_push(self.root) if e.get("commit_hash") in mine and not e.get("remote")]
        if ours & theirs:
            self._point(aside, local)
            pending.remove_pending_push(self.root, mine)
            for entry in entries:
                pending.queue_pending_push(self.root, entry["commit_hash"], f"{self.project_id}/{aside}")
            self._point(branch, remote)
            return Reconciled(aside, local, True)
        tree = self._tree(local)
        changes = {p: ({"__entry__": tree[p]} if p in tree else None) for p in ours}
        pending.remove_pending_push(self.root, mine)
        self._point(branch, remote)
        try:
            tip = commit_changes(self, remote, branch, changes, message, push=True).commit  # type: ignore[arg-type]
        except StorageError as error:
            if error.reason != "nothing_to_commit":
                self._point(branch, local)
                for entry in entries:
                    pending.queue_pending_push(self.root, entry["commit_hash"], entry.get("ref_name"))
                raise
            tip = remote
        return Reconciled(branch, tip, False)

    def tags(self) -> dict[str, str]:
        """Tag name -> the commit it names."""
        found = {}
        for name in refs.tag_names(self.root):
            tag = refs.read_tag(self.root, name)
            if tag and _is_full_hash(str(tag["target"])):
                found[name] = str(tag["target"])
        return found

    def recent_commits(self, limit: int = 1000) -> list[str]:
        """The newest commits first, by the time their file was written."""
        folder = self.root / ".av" / "commits"
        if not folder.is_dir():
            return []
        stamped = sorted(((p.stat().st_mtime_ns, p.stem) for p in folder.glob("*.json")), reverse=True)
        return [stem for _time, stem in stamped if _is_full_hash(stem)][:limit]


def quiet_mode() -> bool:
    """Whether quiet mode asks background work to stop now (a game, a battery, little memory, or the user)."""
    from av_cli import quiet

    return quiet.active()


def quiet_limits(quiet_now: bool, prefetch: int, memory: int, idle_after: int, mounts: int) -> tuple[int, int, int]:
    """(read-ahead budget, memory cache, seconds an unused runtime stays) under quiet mode; never higher than given."""
    from av_cli import quiet_rules

    return quiet_rules.limits(quiet_now, prefetch, memory, idle_after, mounts)


def open_repository(path: str | os.PathLike[str]) -> Repository:
    """Opens the repository whose root is `path` or the nearest folder above it with an `.av` directory."""
    start = Path(path).resolve()
    for candidate in (start, *start.parents):
        if (candidate / ".av").is_dir():
            from av_engine.repo import load_config

            return Repository(candidate, dict(load_config(candidate)))
    raise _fail("not_a_repo", f"{start} is not inside an Aether Vault repository", "not_a_repo")


def credential_for(url: str, account: str | None = None) -> str | None:
    """The token this user holds for the registry at `url` (never for another server), or None. A locked account
    raises `account_locked`; the caller decides whether to go on without a credential."""
    from av_engine import accounts_store

    if not accounts_store.exists():
        return None
    found = accounts_store.credential_for(url, account)
    if found is None:
        return None
    if found is accounts_store.LOCKED:
        raise _fail("account_locked", "the account is locked: run `av account unlock`", "account_locked")
    return str(found)


def _driver_policy(client: Any) -> dict[str, object]:
    try:
        response = client.session.get(f"{client.server_url}/api/driver/policy", timeout=client._timeout)
        if response.status_code == 404:
            return {}
        response.raise_for_status()
        return dict(response.json().get("policy") or {})
    except Exception as exc:
        raise _remote_error(exc) from exc


def _remote_error(exc: BaseException) -> StorageError:
    """Maps what the registry client raises to the published codes."""
    from av_engine import client as vc
    from av_engine import exceptions as ex

    if isinstance(exc, StorageError):
        return exc
    for kind, code in ((vc.AccountLockedError, "account_locked"), (vc.PlanRequiredError, "plan_required"),
                       (vc.PolicyDeniedError, "policy_denied"), (vc.InTrashError, "validation"),
                       (vc.AuthenticationError, "auth_failed")):  # the most specific first: all are AuthenticationError
        if isinstance(exc, kind):
            return _fail(code, str(exc), "in_trash" if code == "validation" else code)
    if isinstance(exc, ex.IntegrityFailedError):
        return _fail("integrity_failed", str(exc), "commit_corrupt")
    if isinstance(exc, ex.MissingObjectError):
        return _fail("validation", str(exc), "not_found")
    if isinstance(exc, ex.NetworkError):
        offline = _fail("validation", str(exc), "unavailable_offline")
        offline.retry_after = exc.retry_after
        return offline
    if isinstance(exc, ex.InsecureTransportError):
        return _fail("validation", str(exc), "insecure_transport")
    if isinstance(exc, SDKError):
        return _fail(exc.code, exc.message, exc.code)
    return _fail("validation", str(exc), "remote_error")


class RemoteObjects(ObjectSource):
    """Objects on a registry. Bytes are never trusted: `fetch` hashes them, `read` leaves that to the caller."""

    def __init__(self, client: Any, flags: Mapping[str, object]) -> None:
        self.client = client
        self._flags = flags

    def capabilities(self) -> Capabilities:
        return Capabilities(range_reads=bool(self._flags.get("range_reads", False)) and not self.client.ranges_ignored,
                            batch_download=bool(self._flags.get("batch_download", False)), resume=True,
                            compressed_objects=False, local=False)

    def has(self, digest: str) -> bool:
        _check_digest(digest)
        try:
            return bool(self.client.object_exists(digest))
        except Exception as exc:
            raise _remote_error(exc) from exc

    def read(self, digest: str, start: int = 0, end: int | None = None, cancel: CancelToken | None = None) -> Iterator[bytes]:
        _check_digest(digest)
        if start < 0 or (end is not None and end < start):
            raise _fail("validation", f"bad byte range {start}-{end}", "bad_range")
        stream = None
        try:
            stream = self.client.open_object(digest, start, end) if (start or end is not None) else self.client.open_object(digest)
            yield from _guarded(stream, cancel)
        except StorageError:
            raise
        except Exception as exc:
            raise _remote_error(exc) from exc
        finally:
            if stream is not None:
                stream.close()

    def download_objects_batch(self, items: dict[str, Path]) -> set[str]:
        """Many small objects in one request, each checked against its hash; empty where the registry cannot."""
        if not self._flags.get("batch_download"):
            return set()
        try:
            return set(self.client.download_objects_batch(items))
        except Exception as exc:
            raise _remote_error(exc) from exc

    def fetch(self, digest: str, dest: Path, *, cancel: CancelToken | None = None,
              progress: Callable[[int], None] | None = None) -> Path:
        part = dest.with_name(dest.name + f".part.{os.getpid()}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        h = hashlib.sha256()
        done = 0
        try:
            with open(part, "wb") as out:
                for block in self.read(digest, cancel=cancel):
                    h.update(block)
                    out.write(block)
                    done += len(block)
                    if progress is not None:
                        progress(done)
            if h.hexdigest() != digest:
                raise _fail("integrity_failed", f"object {digest[:12]} from the registry does not match its hash", "hash_mismatch")
            part.replace(dest)
        finally:
            part.unlink(missing_ok=True)
        return dest


class RemoteRepository:
    """One project on a registry. Resolving needs the registry; reading pieces afterwards needs only verified bytes."""

    def __init__(self, client: Any, project: Mapping[str, Any], flags: Mapping[str, object]) -> None:
        self.client = client
        self.project_id = str(project.get("project_id", ""))
        self.name = str(project.get("project_name", ""))
        self.objects = RemoteObjects(client, flags)
        self._flags = flags
        # A cluster workload's credential reads an object only together with the commit that holds it.
        self._workload = str(client.session.headers.get("Authorization", "")).startswith("Bearer avw_")

    def capabilities(self) -> Capabilities:
        return self.objects.capabilities()

    def workload_credential(self) -> str | None:
        """The current credential when it is a cluster workload's, else None. A neighbour node is shown it, so that the
        registry can say whether that workload may read an object."""
        header = str(self.client.session.headers.get("Authorization", ""))
        return header.removeprefix("Bearer ") if self._workload else None

    def renew(self, credential: str) -> None:
        """Replaces a short-lived credential of the same reader; what was resolved stays."""
        self.client.session.headers["Authorization"] = f"Bearer {credential}"

    def resolve(self, ref: str, allow_unverified: bool = False) -> Snapshot:
        """The commit `ref` names on the registry: a full hash, a branch, or a tag. A row the registry sends without
        its original payload cannot be re-hashed, so it is refused unless `allow_unverified` (then `verified` is False)."""
        from av_engine import sync

        try:
            commit_hash = ref if _is_full_hash(ref) else self._ref_target(ref)
            row = self.client.get_commit(commit_hash)
            if row is None:
                raise _fail("validation", f"the registry has no commit {commit_hash[:12]}", "unknown_revision")
            exact = sync.verified_payload(row)
            if exact is None and not allow_unverified:
                raise _fail("integrity_failed", f"commit {commit_hash[:12]} came without its payload and cannot be verified; "
                            "pass allow_unverified to use it anyway", "unverifiable_commit")
            commit = sync.normalize_commit_row(row)
            if self._workload:
                self.client.session.headers["X-AV-Commit"] = commit_hash
            return snapshot_from_commit(commit, ref, verified=exact is not None)
        except StorageError:
            raise
        except Exception as exc:
            raise _remote_error(exc) from exc

    def commit_of(self, ref: str) -> str:
        """The commit `ref` names, without reading it."""
        try:
            commit_hash = ref if _is_full_hash(ref) else self._ref_target(ref)
        except StorageError:
            raise
        except Exception as exc:
            raise _remote_error(exc) from exc
        if self._workload:
            self.client.session.headers["X-AV-Commit"] = commit_hash
        return commit_hash

    def has_commit(self, commit: str) -> bool:
        return True  # whoever built something from it had it from here; rights are checked by the cache

    def _ref_target(self, ref: str) -> str:
        for name in (f"{self.project_id}/{ref}", f"{self.project_id}/tags/{ref}"):
            found = self.client.get_ref_full(name)
            if found and _is_full_hash(str(found.get("commit_hash", ""))):
                return str(found["commit_hash"])
        raise _fail("validation", f"'{ref}' names no branch or tag of project {self.name or self.project_id}", "unknown_revision")

    def driver_policy(self) -> dict[str, object]:
        """The company's rules for AV Driver mounts; empty when it has none or the registry predates them."""
        return _driver_policy(self.client)

    def driver_profiles(self) -> list[dict[str, Any]]:
        """The mount settings the company keeps on the registry."""
        try:
            response = self.client.session.get(f"{self.client.server_url}/api/driver/profiles", timeout=self.client._timeout)
            if response.status_code == 404:
                return []
            response.raise_for_status()
            return [dict(row) for row in response.json()]
        except Exception as exc:
            raise _remote_error(exc) from exc

    def driver_event(self, event: Mapping[str, object]) -> bool:
        """Reports a mount event; True when the registry recorded it. Never raises: a lost report must not stop a mount."""
        try:
            response = self.client.session.post(f"{self.client.server_url}/api/driver/events", json=dict(event),
                                                timeout=self.client._timeout)
            return response.status_code == 200 and bool(response.json().get("recorded"))
        except Exception:
            return False

    def commit_signed(self, commit_hash: str) -> bool:
        """True when the commit carries a signature that holds."""
        from av_core import signing

        try:
            row = self.client.get_commit(commit_hash)
            return bool(row and isinstance(row.get("signature"), dict) and signing.verify_signature(row)[0])
        except signing.SigningUnavailable as exc:
            raise _fail("validation", str(exc), "no_signing") from exc
        except Exception as exc:
            raise _remote_error(exc) from exc

    def branches(self) -> dict[str, str]:
        prefix = f"{self.project_id}/"
        return {k[len(prefix):]: v for k, v in self._refs().items() if k.startswith(prefix) and not k.startswith(prefix + "tags/")}

    def tags(self) -> dict[str, str]:
        prefix = f"{self.project_id}/tags/"
        return {k[len(prefix):]: v for k, v in self._refs().items() if k.startswith(prefix)}

    def recent_commits(self, limit: int = 1000) -> list[str]:
        try:
            rows = self.client.list_commits(self.project_id, limit=limit)
        except Exception as exc:
            raise _remote_error(exc) from exc
        return [str(row.get("hash") or row.get("commit_hash")) for row in rows][:limit]

    def _refs(self) -> dict[str, str]:
        try:
            return dict(self.client.list_refs(project_id=self.project_id))
        except Exception as exc:
            raise _remote_error(exc) from exc

    def close(self) -> None:
        self.client.close()

    def __enter__(self) -> "RemoteRepository":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def _is_full_hash(text: str) -> bool:
    return len(text) == 64 and all(c in "0123456789abcdef" for c in text)


def open_remote(url: str, project: str, credential: str | None = None) -> RemoteRepository:
    """Connects to the registry at `url` and picks `project` (id, name or unique name prefix). The credential is sent
    only to this `url`, and never over plain HTTP to a remote host."""
    from av_engine import transport
    from av_engine import sync
    from av_engine.client import VaultClient

    try:
        transport.check(url, credential)
        client = VaultClient(url, credential)
    except Exception as exc:
        raise _remote_error(exc) from exc
    try:
        picked = sync.resolve_project(client, project)
        flags: dict[str, object] = {}
        try:
            health = client.session.get(f"{client.server_url}/api/health", timeout=client._timeout)
            body = health.json() if health.status_code == 200 else {}
            flags = dict(body.get("driver") or {}) if isinstance(body, dict) else {}
        except Exception:
            flags = {}
        if credential and credential.startswith("avw_"):
            flags["batch_download"] = False  # a workload reads object by object, each checked against its commit
        return RemoteRepository(client, picked, flags)
    except Exception as exc:
        client.close()
        raise _remote_error(exc) from exc


def frame_encode(message: dict[str, Any]) -> bytes:
    """One length-prefixed JSON frame, the daemon's wire format (a frame is at most 8 MiB)."""
    from av_cli import daemon_protocol

    return daemon_protocol.encode_frame(message)


def frame_decode(read: Callable[[int], bytes]) -> dict[str, Any]:
    """Reads one frame through `read(n)`; raises `StorageError` on a damaged or oversized frame."""
    from av_cli import daemon_protocol

    try:
        return daemon_protocol.decode_frame(read)
    except daemon_protocol.ProtocolError as exc:
        raise _fail("validation", str(exc), "bad_frame") from exc


def user_runtime_dir() -> Path:
    """Where per-user runtime files (sockets, locks, secrets) live."""
    from av_engine import daemon_common

    return daemon_common.user_runtime_dir()


def dump_signatures() -> str:
    """The public surface as text, so a test can fail when a signature changes without a contract bump."""
    import inspect

    lines = [f"CONTRACT_VERSION = {CONTRACT_VERSION}"]
    for name in sorted(__all__):
        obj = globals()[name]
        if inspect.isclass(obj):
            lines.append(f"class {name}")
            for member, value in sorted(vars(obj).items()):
                if not member.startswith("_") and callable(value):
                    lines.append(f"  {member}{inspect.signature(value)}")
        elif callable(obj):
            lines.append(f"def {name}{inspect.signature(obj)}")
    return "\n".join(lines)


__all__ = [
    "CONTRACT_VERSION", "StorageError", "cover_problem", "CancelToken", "Piece", "FileEntry", "Snapshot", "Capabilities",
    "ObjectSource", "LocalObjects", "Repository", "open_repository", "RemoteObjects", "RemoteRepository", "open_remote",
    "credential_for", "frame_encode", "frame_decode", "user_runtime_dir", "pieces_of", "snapshot_from_commit", "verify_file",
    "gguf_tensors", "hardware_facts", "available_memory_mb", "ungroup", "ungroup_backends", "prefer_ungroup", "sign_document", "verify_document", "reader_scope", "remote_spec",
]


@dataclass(frozen=True)
class CommitResult:
    commit: str
    branch: str
    base: str | None


def repository_beside(path: str | Path, remote: RemoteRepository, commit: str) -> Repository:
    """The local repository that takes a commit made on top of `commit` of a registry project: the one at `path`, which must
    hold that project, or a new one in an empty folder, without files and without a stored credential. The record of
    `commit` is fetched into it; the files of the version stay on the registry."""
    from av_engine import sync
    from av_engine import repo as engine_repo

    target = Path(path).resolve()
    made = target / ".av"
    # `HEAD` is written last: without it, and with nothing stored, a setup that was cut off is made again.
    half_made = made.is_dir() and not (made / "HEAD").is_file() and not any(
        next((made / kind).glob("*"), None) for kind in ("commits", "objects"))
    if half_made or not made.is_dir():
        if target.exists() and (not target.is_dir() or any(child.name != ".av" for child in target.iterdir())):
            raise _fail("validation", f"{target} is neither an AV repository nor an empty folder", "not_a_repo")
        target.mkdir(parents=True, exist_ok=True)
        engine_repo._init_repo_structure(target, {"remote_url": remote.client.server_url, "login_mode": "local",
                                           "project_id": remote.project_id, "project_name": remote.name})
    repository = open_repository(target)
    if repository.project_id != remote.project_id:
        held = repository.config.get("project_name") or repository.project_id
        raise _fail("validation", f"{target} holds project {held}, the mount shows {remote.name or remote.project_id}", "other_project")
    if sync.load_local_commit(target, commit) is None:
        try:
            row = remote.client.get_commit(commit)
        except Exception as exc:
            raise _remote_error(exc) from exc
        if row is None:
            raise _fail("validation", f"the registry has no commit {commit[:12]}", "unknown_revision")
        try:
            record = sync.normalize_commit_row(row)  # the record as it was hashed, checked against its id
        except Exception as exc:
            raise _remote_error(exc) from exc
        sync.write_fetched_commit(target, record)
    return repository


def commit_changes(repo: Repository, base: str | None, branch: str, changes: Mapping[str, Path | None], message: str,
                   push: bool = False) -> CommitResult:
    """One commit with `changes` on top of `base` (a path maps to the file with its new content, None deletes it), onto `branch`.
    Goes through the single commit writer; the user's index and working tree are not touched. A branch that moved since `base`
    is refused with reason `branch_moved` (exit 14) and nothing is written."""
    from av_engine import commitpath, treecommit

    try:
        commit = treecommit.commit_tree_changes(repo.root, base=base, branch=branch, changes=dict(changes), message=message, push=push)
    except commitpath.BranchMovedError as exc:
        raise _fail("merge_conflict", str(exc), "branch_moved") from exc
    except commitpath.NothingChangedError as exc:
        raise _fail("nothing_to_commit", str(exc), "nothing_to_commit") from exc
    except AetherVaultException as exc:
        raise _fail("validation", str(exc), "commit_refused") from exc
    return CommitResult(commit, branch, base)
