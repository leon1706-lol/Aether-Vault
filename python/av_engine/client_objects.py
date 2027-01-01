"""The object half of the registry client: upload, download (checked against the hash) and existence checks."""
from __future__ import annotations

import hashlib
import os
import tempfile
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

import click
import requests

from av_engine.refusals import ObjectIntegrityError


class _Discard:
    def write(self, _data) -> None:
        pass


class ObjectCalls:
    """Mixed into `VaultClient`, which holds the session, the address and the way a refusal is reported."""

    session: requests.Session
    server_url: str
    _timeout: tuple[float, float]
    _encodings: frozenset[str] | None

    if TYPE_CHECKING:
        def _raise_for_auth(self, resp: requests.Response) -> None: ...

        def server_available(self) -> bool: ...

    def upload_object(self, file_path: Path, sha256_hash: str, known_missing: bool = False) -> bool:
        """Upload `file_path` as object `sha256_hash`. Pass known_missing=True to skip the
        HEAD existence check when the caller already confirmed it's missing."""
        url = f"{self.server_url}/api/objects/{sha256_hash}"
        try:
            if not known_missing:
                head_resp = self.session.head(url, timeout=self._timeout)
                self._raise_for_auth(head_resp)
                if head_resp.status_code == 200:
                    return True # Already exists

            from av_core import codec as objcodec

            if objcodec.is_encoded(file_path) and objcodec.ENCODING in self.object_encodings():
                with open(file_path, 'rb') as f:  # already compressed locally: sent as is, the registry decodes and verifies
                    resp = self.session.post(url, data=f, headers={"X-AV-Object-Encoding": objcodec.ENCODING},
                                             timeout=self._timeout)
            elif objcodec.is_encoded(file_path):  # an older registry: it must receive the raw bytes
                resp = self.session.post(url, data=objcodec.iter_object(file_path), timeout=self._timeout)
            else:
                resp = self._post_raw(url, file_path)
            self._raise_for_auth(resp)
            return resp.status_code == 201
        except (requests.exceptions.RequestException, ValueError) as e:
            click.echo(f"Error uploading object: {e}", err=True)
            return False

    def _post_raw(self, url: str, file_path: Path):
        """Sends a raw store file, compressed on the way when this command asked for it (`push --compress`)."""
        from av_core import codec as objcodec

        from av_engine import objstore

        with open(file_path, 'rb') as f:
            size = os.fstat(f.fileno()).st_size
            if (objstore.compression_enabled() and size >= objcodec.MIN_SIZE and not objcodec.starts_with_magic(file_path)
                    and objcodec.ENCODING in self.object_encodings()):
                stride = objcodec.pick_stride(f.read(objcodec.SAMPLE))
                f.seek(0)
                if stride is not None:
                    with tempfile.TemporaryFile() as packed:
                        if objcodec.encode_stream(f, size, packed, stride) < size:
                            packed.seek(0)
                            return self.session.post(url, data=packed, headers={"X-AV-Object-Encoding": objcodec.ENCODING},
                                                     timeout=self._timeout)
                    f.seek(0)
            return self.session.post(url, data=f, timeout=self._timeout)

    def object_encodings(self) -> frozenset[str]:
        """Compressed upload encodings the registry accepts, from its /api/health; empty for an older one or when unreachable."""
        if getattr(self, "_encodings", None) is None:
            self.server_available()
        return getattr(self, "_encodings", None) or frozenset()

    def download_object(self, sha256_hash: str, dest_path: Path, encoded: bool = False) -> bool:
        """Downloads `sha256_hash` to `dest_path`: written to `.part` (resumed after an interruption), verified
        against its own SHA-256, then renamed into place. Wrong bytes are never published."""
        url = f"{self.server_url}/api/objects/{sha256_hash}"
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        # An interrupted download stays as `.part` and is continued with a Range request next time.
        part = dest_path.with_name(dest_path.name + ".part")
        for attempt in (1, 2):
            if part.is_symlink():  # from a received repository: writing would go through the link
                part.unlink()
            have = part.stat().st_size if part.is_file() else 0
            # `encoded` asks for the avz1 form (the store keeps it as is); an older registry ignores the header.
            headers = {"X-AV-Accept-Object-Encoding": "avz1"} if encoded else {}
            if have:
                headers["Range"] = f"bytes={have}-"
            try:
                accept = {"headers": headers} if headers else {}
                with self.session.get(url, stream=True, timeout=self._timeout, **accept) as resp:
                    self._raise_for_auth(resp)
                    if resp.status_code == 416 and have:
                        part.unlink()
                        continue
                    if resp.status_code not in (200, 206):
                        if resp.status_code == 503:
                            self._say_restoring(sha256_hash, resp)
                        return False
                    resumed = resp.status_code == 206
                    with open(part, "ab" if resumed else "wb") as f:
                        got = self._write_hashing(resp.iter_content(chunk_size=1024 * 1024), f)
                    packed = encoded and resp.headers.get("X-AV-Object-Encoding") == "avz1"
                if packed:
                    got = self._decoded_hash(part)
                elif resumed:
                    with open(part, "rb") as f:
                        got = self._write_hashing(iter(lambda: f.read(1024 * 1024), b""), _Discard())
                if got == sha256_hash:
                    part.replace(dest_path)
                    return True
                part.unlink(missing_ok=True)
                if resumed and attempt == 1:
                    continue  # the kept bytes were wrong: fetch the whole object once
                raise ObjectIntegrityError(
                    f"downloaded content for {sha256_hash[:12]}… hashes to {got[:12]}… -- discarding, not "
                    "publishing a corrupt/mismatched object")
            except (requests.exceptions.RequestException, ObjectIntegrityError) as e:
                click.echo(f"Error downloading object: {e}", err=True)
                return False
        return False  # pragma: no cover - the second attempt always returns or raises

    def open_object(self, sha256_hash: str, start: int | None = None, end: int | None = None,
                    chunk_size: int = 1024 * 1024):
        """Streams the raw, UNVERIFIED bytes of an object, or of bytes `[start, end)` of it; the caller hashes what it
        needs. A registry that ignores the range answers 200: the prefix is skipped here and `ranges_ignored` is set,
        so a caller can stop asking. Raises `MissingObjectError` (404) or `NetworkError`; a 401 raises as usual."""
        from av_engine.exceptions import MissingObjectError, NetworkError

        headers: dict = {}
        ranged = start is not None or end is not None
        lo = start or 0
        if ranged:
            headers["Range"] = f"bytes={lo}-" + ("" if end is None else str(end - 1))
        try:
            with self.session.get(f"{self.server_url}/api/objects/{sha256_hash}", stream=True, timeout=self._timeout,
                                  headers=headers) as resp:
                self._raise_for_auth(resp)
                if resp.status_code == 404:
                    raise MissingObjectError(f"object {sha256_hash[:12]} is not on the registry")
                if resp.status_code == 416:
                    return
                if resp.status_code not in (200, 206):
                    if resp.status_code == 503:
                        self._say_restoring(sha256_hash, resp)
                    refused = NetworkError(f"registry answered {resp.status_code} for object {sha256_hash[:12]}")
                    asked = resp.headers.get("Retry-After", "")
                    refused.retry_after = float(asked) if asked.isdigit() else 0.0  # the date form is left to our own schedule
                    raise refused
                skip, left = 0, None
                if ranged and resp.status_code == 206:
                    served = resp.headers.get("Content-Range", "")
                    if not served.startswith(f"bytes {lo}-"):
                        raise NetworkError(f"registry answered the wrong range for object {sha256_hash[:12]}: {served!r}")
                elif ranged:
                    self.ranges_ignored = True
                    skip = lo
                    left = None if end is None else max(end - lo, 0)
                for block in resp.iter_content(chunk_size=chunk_size):
                    if skip:
                        cut = min(skip, len(block))
                        block, skip = block[cut:], skip - cut
                    if left is not None:
                        block = block[:left]
                        left -= len(block)
                    if block:
                        yield block
                    if left == 0:
                        return
        except requests.exceptions.RequestException as e:
            raise NetworkError(f"could not read object {sha256_hash[:12]} from the registry: {e}") from e

    ranges_ignored = False

    @staticmethod
    def _write_hashing(chunks, sink) -> str:
        """Writes `chunks` to `sink` and returns their SHA-256. From the second chunk on, hashing runs on its own thread
        so it overlaps with receiving and writing the next one; a one-chunk object never pays for a thread."""
        digest = hashlib.sha256()
        chunks = iter(chunks)
        first = next(chunks, b"")
        sink.write(first)
        second = next(chunks, None)
        if second is None:
            digest.update(first)
            return digest.hexdigest()
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=1) as hasher:
            pending = hasher.submit(digest.update, first)
            chunk = second
            while chunk is not None:
                pending.result()  # one chunk in flight: bounded memory, and updates stay in order
                pending = hasher.submit(digest.update, chunk)
                sink.write(chunk)
                chunk = next(chunks, None)
            pending.result()
        return digest.hexdigest()

    @staticmethod
    def _decoded_hash(path: Path) -> str:
        from av_engine import objstore

        try:
            return objstore.hash_object(path)
        except ValueError:
            return "damaged compressed data"

    @staticmethod
    def _say_restoring(sha256_hash: str, resp) -> None:
        try:
            detail = resp.json()["detail"]
            if detail["error"] != "restoring":
                return
            minutes = max(int(detail["retry_after"]) // 60, 1)
        except (ValueError, KeyError, TypeError):
            return
        click.echo(f"{sha256_hash[:12]}… is in cold storage and is being restored; "
                   f"try again in about {minutes} minutes.", err=True)

    def download_objects_batch(self, items: dict[str, Path]) -> set[str]:
        """Fetches many small objects in one request; returns the hashes stored under their destination paths. Every
        frame is verified against its own hash before it is published. Returns an empty set when the server predates the
        endpoint or the request fails, so the caller falls back to per-object downloads."""
        if not items:
            return set()
        done: set[str] = set()
        try:
            with self.session.post(f"{self.server_url}/api/sync/batch-download", json=list(items), stream=True,
                                   timeout=self._timeout) as resp:
                self._raise_for_auth(resp)
                if resp.status_code != 200:
                    return set()
                stream = resp.raw
                while header := stream.read(72, decode_content=True):
                    if len(header) != 72:
                        break
                    digest_hex, size = header[:64].decode("ascii"), int.from_bytes(header[64:], "big")
                    data = stream.read(size, decode_content=True)
                    dest = items.get(digest_hex)
                    if len(data) != size or dest is None or hashlib.sha256(data).hexdigest() != digest_hex:
                        break
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    tmp = dest.with_name(dest.name + f".tmp.{uuid.uuid4().hex}")
                    try:
                        tmp.write_bytes(data)
                        tmp.replace(dest)
                    finally:
                        tmp.unlink(missing_ok=True)
                    done.add(digest_hex)
        except (requests.exceptions.RequestException, ValueError, OSError):
            pass
        return done

    def object_exists(self, sha256_hash: str) -> bool:
        url = f"{self.server_url}/api/objects/{sha256_hash}"
        try:
            resp = self.session.head(url, timeout=self._timeout)
            self._raise_for_auth(resp)
            return resp.status_code == 200
        except requests.exceptions.RequestException:
            return False

    def batch_check_objects(self, sha256_hashes: list[str]) -> set[str]:
        """Subset of `sha256_hashes` that already exist on the server, in a single round
        trip instead of one HEAD request per hash."""
        if not sha256_hashes:
            return set()
        url = f"{self.server_url}/api/sync/batch-objects"
        try:
            resp = self.session.post(url, json=sha256_hashes, timeout=self._timeout)
            self._raise_for_auth(resp)
            if resp.status_code == 200:
                return set(resp.json().get("found", []))
        except requests.exceptions.RequestException as e:
            click.echo(f"Error checking object batch: {e}", err=True)
        return set()
