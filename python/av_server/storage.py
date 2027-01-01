import asyncio
import os
import json
import shutil
import hashlib
import re
from pathlib import Path
from typing import AsyncIterator

from av_core import codec as objcodec

_HEX64 = re.compile(r"[0-9a-f]{64}")
_TENANT_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_COMMIT_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")


def _contained(root: Path, candidate: Path) -> Path:
    """`candidate` normalised, or ValueError when it is not inside `root`. Every on-disk path the registry builds from request data goes through here."""
    base = os.path.join(os.path.normpath(os.path.abspath(root)), "")
    full = os.path.normpath(os.path.abspath(candidate))
    if not full.startswith(base):  # one plain prefix test: code scanning recognises it as the barrier
        raise ValueError("path escapes the storage root")
    return Path(full)


class CASStorage:
    def __init__(self, base_path: Path = Path('/data'), legacy_fallback: bool = True):
        # False in the cloud: the flat pre-tenancy files belong to no tenant.
        self.legacy_fallback = legacy_fallback
        self.base_path = base_path
        self.objects_dir = self.base_path / 'objects'
        self.commits_dir = self.base_path / 'commits'
        self.refs_dir = self.base_path / 'refs'
        
        self.objects_dir.mkdir(parents=True, exist_ok=True)
        self.commits_dir.mkdir(parents=True, exist_ok=True)
        self.refs_dir.mkdir(parents=True, exist_ok=True)

    def _object_path(self, sha256_hash: str, tenant_id: str | None = None) -> Path:
        """`tenant_id=None` (default `shared` isolation mode) is the exact flat layout
        this method has always used. A real tenant_id (`AV_CAS_ISOLATION=isolated`)
        nests the object under its own tenant directory instead, so two tenants'
        identical bytes are physically stored twice rather than deduplicated."""
        if not _HEX64.fullmatch(sha256_hash):
            raise ValueError("object hash must be 64 lowercase hex characters")
        if tenant_id is None:
            return _contained(self.objects_dir, self.objects_dir / sha256_hash[:2] / sha256_hash[2:])
        if not _TENANT_ID.fullmatch(tenant_id):
            raise ValueError("tenant id holds characters not allowed in a path")
        return _contained(self.objects_dir, self.objects_dir / tenant_id / sha256_hash[:2] / sha256_hash[2:])

    def _commit_path(self, commit_hash: str) -> Path:
        if not _COMMIT_ID.fullmatch(commit_hash):
            raise ValueError("commit id holds characters not allowed in a path")
        return _contained(self.commits_dir, self.commits_dir / f"{commit_hash}.json")

    def _safe_ref_path(self, ref_name: str) -> Path:
        """Resolve a ref name under refs_dir, rejecting any path-traversal escape.

        Defence in depth: even though callers validate ref names, never let a crafted
        name resolve outside the refs directory (arbitrary file read/write).
        """
        try:
            return _contained(self.refs_dir, self.refs_dir / ref_name)
        except ValueError:
            raise ValueError(f"Ref name escapes refs directory: {ref_name}") from None

    async def store_object(self, sha256_hash: str, data_stream: AsyncIterator[bytes],
                           tenant_id: str | None = None) -> Path:
        target_path = self._object_path(sha256_hash, tenant_id)
        if target_path.exists():
            return target_path

        target_path.parent.mkdir(parents=True, exist_ok=True)
        import uuid
        temp_path = target_path.with_name(target_path.name + f".tmp.{uuid.uuid4().hex}")

        sha256 = hashlib.sha256()
        # V1.6.0 (Probleme.md real bug): this used to call `f.write(chunk)` directly inside
        # this coroutine for every chunk off the network -- a synchronous, blocking disk
        # write on the SAME event loop this single-worker uvicorn process uses to serve
        # every other concurrent request. A large/slow upload could stall the whole server,
        # not just its own connection. Chunks are now buffered up to 4 MiB and flushed via
        # `asyncio.to_thread`, so the actual write (and its hash update, done in the same
        # offloaded call rather than adding a second thread-hop) never blocks the loop.
        BUFFER_CAP = 4 * 1024 * 1024
        buf = bytearray()

        def _write_and_hash(data: bytes) -> None:
            f.write(data)
            sha256.update(data)

        try:
            with open(temp_path, 'wb') as f:
                async for chunk in data_stream:
                    buf.extend(chunk)
                    if len(buf) >= BUFFER_CAP:
                        await asyncio.to_thread(_write_and_hash, bytes(buf))
                        buf.clear()
                if buf:
                    await asyncio.to_thread(_write_and_hash, bytes(buf))

            actual_hash = sha256.hexdigest()
            if actual_hash != sha256_hash:
                raise ValueError(f"Hash mismatch. Expected {sha256_hash}, got {actual_hash}")

            await asyncio.to_thread(shutil.move, temp_path, target_path)
            return target_path
        except Exception:
            # Clean up temp file only on error — never after successful move
            if temp_path.exists():
                temp_path.unlink()
            raise

    def object_exists(self, sha256_hash: str, tenant_id: str | None = None) -> bool:
        return self.get_object_path(sha256_hash, tenant_id) is not None

    def get_object_path(self, sha256_hash: str, tenant_id: str | None = None) -> Path | None:
        """`tenant_id` given (isolated mode): checks the tenant-scoped path FIRST, then
        falls back to the flat legacy path, so an object stored before switching to
        isolated mode keeps being served with zero migration step."""
        if tenant_id is not None:
            scoped = self._object_path(sha256_hash, tenant_id)
            if scoped.exists():
                return scoped
            if not self.legacy_fallback:
                return None
        flat = self._object_path(sha256_hash, None)
        return flat if flat.exists() else None

    def get_object_size(self, sha256_hash: str, tenant_id: str | None = None) -> int | None:
        p = self.get_object_path(sha256_hash, tenant_id)
        return self.raw_size(p) if p else None

    @staticmethod
    def raw_size(path: Path) -> int:
        """The object's own size, whether or not it is stored compressed."""
        declared = objcodec.decoded_size(path)
        return path.stat().st_size if declared is None else declared

    def store_commit(self, commit_hash: str, commit_data: dict) -> None:
        p = self._commit_path(commit_hash)
        temp_p = p.with_suffix('.tmp')
        with open(temp_p, 'w') as f:
            json.dump(commit_data, f, indent=2)
        shutil.move(temp_p, p)

    def get_commit(self, commit_hash: str) -> dict | None:
        if not self.legacy_fallback:
            return None
        try:
            p = self._commit_path(commit_hash)
        except ValueError:
            return None
        if not p.exists():
            return None
        with open(p, 'r') as f:
            return json.load(f)

    def update_ref(self, ref_name: str, commit_hash: str) -> None:
        p = self._safe_ref_path(ref_name)
        p.parent.mkdir(parents=True, exist_ok=True)
        temp_p = p.with_name(p.name + ".tmp")
        with open(temp_p, 'w') as f:
            f.write(commit_hash)
        shutil.move(temp_p, p)

    def get_ref(self, ref_name: str) -> str | None:
        p = self._safe_ref_path(ref_name)
        if not self.legacy_fallback or not p.exists():
            return None
        return p.read_text().strip()

    def list_refs(self) -> dict:
        if not self.legacy_fallback:
            return {}
        refs = {}
        for root, _, files in os.walk(self.refs_dir):
            for file in files:
                rel_path = str(Path(root).relative_to(self.refs_dir) / file)
                rel_path = rel_path.replace('\\', '/').lstrip('./')
                refs[rel_path] = (Path(root) / file).read_text().strip()
        return refs

    def get_storage_stats(self) -> dict:
        if not self.legacy_fallback:
            return {"total_objects": 0, "total_commits": 0, "total_refs": 0, "total_size_bytes": 0}
        total_objects = 0
        total_size = 0
        for root, _, files in os.walk(self.objects_dir):
            for file in files:
                total_objects += 1
                total_size += (Path(root) / file).stat().st_size
                
        total_commits = len(list(self.commits_dir.glob("*.json")))
        total_refs = sum(len(files) for _, _, files in os.walk(self.refs_dir))
        
        return {
            "total_objects": total_objects,
            "total_commits": total_commits,
            "total_refs": total_refs,
            "total_size_bytes": total_size
        }
