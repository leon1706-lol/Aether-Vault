import contextlib
import hashlib
import os
import tempfile
import threading
import time
import uuid
import click
import requests
from pathlib import Path

from av_engine import transport
from . import hints
from av_engine.exceptions import InsecureTransportError


def _default_timeout() -> tuple[float, float]:
    """(connect, read) timeout in seconds for every request except server_available()
    (which keeps its own short, fixed 2s probe timeout). V1.6.0 (Probleme.md): no request
    in this module had a timeout at all before except that one probe -- a stalled upload or
    download blocked its worker thread forever, with no way to recover short of killing the
    process. AV_HTTP_TIMEOUT overrides the read half only; connect stays a fixed 5s -- a
    hung DNS/TCP handshake should fail fast regardless of how long the caller expects the
    transfer itself to take."""
    read = 120.0
    override = os.environ.get("AV_HTTP_TIMEOUT", "").strip()
    if override:
        try:
            read = float(override)
        except ValueError:
            pass
    return (5.0, read)


class AuthenticationError(Exception):
    """Raised when the server rejects a request with 401 — either no token was sent at all,
    or the one sent doesn't match the server's AV_API_TOKEN ("Protected" mode). Callers (CLI
    commands) catch this to prompt for the current token interactively rather than letting it
    look like a generic network/not-found failure."""


class PlanRequiredError(AuthenticationError):
    """The server refused a write because the plan ended or has no room. A subclass of AuthenticationError so every
    caller treats it alike: stop, keep the queue, say why."""

    av_code = "plan_required"


class InTrashError(AuthenticationError):
    """The project or branch was deleted and is still restorable; nothing is lost, the queue stays."""

    av_code = "validation"


class PolicyDeniedError(AuthenticationError):
    """A company rule on the registry refused the change."""

    av_code = "policy_denied"


class AccountLockedError(AuthenticationError):
    """The account's PIN lock is on, so nothing is sent."""

    av_code = "account_locked"


_PLAN_REASONS = {
    "trial_ended": "your trial has ended", "storage_full": "the storage of your plan is full",
    "no_plan": "this workspace has no cloud plan", "subscription_ended": "your subscription has ended",
    "license_ended": "your license has expired", "not_in_plan": "your plan does not include this",
}


class RefRaceError(Exception):
    """Raised when update_ref(expected_hash=...) loses a compare-and-swap race. `.current`/
    `.expected` carry both hashes so the caller can attribute the race instead of just
    reporting a generic push failure."""

    def __init__(self, ref_name: str, current: str | None, expected: str):
        self.ref_name = ref_name
        self.current = current
        self.expected = expected
        super().__init__(
            f"ref '{ref_name}' race: expected {expected[:7] if expected else expected}, "
            f"server has {current[:7] if current else '(none)'}"
        )


class _Discard:
    def write(self, _data) -> None:
        pass


class ObjectIntegrityError(Exception):
    """Raised internally by download_object() when the downloaded bytes' SHA-256 doesn't
    match the hash they were fetched by -- never propagated to a caller (download_object
    catches it and returns False, same contract as any other download failure), just gives
    the log line a precise reason instead of a bare False."""


_SHARED_CLIENTS: "dict[tuple[str, str], VaultClient]" = {}
_SHARED_LOCK = threading.Lock()
_SHARED_MAX = 4


def shared_client(server_url: str = 'http://localhost:8000', api_token: str | None = None) -> "VaultClient":
    """A process-wide client for (url, token): repeated calls reuse one session, so a long-lived process (the daemon, an
    SDK caller) skips connection setup. A different url or token is a different client, so a config change never reuses
    stale credentials; the least recently used one beyond four is closed."""
    # The cached client already holds the token in memory, so keying by it exposes nothing a hash would hide.
    key = (server_url.rstrip('/'), api_token or "")
    with _SHARED_LOCK:
        client = _SHARED_CLIENTS.pop(key, None) or VaultClient(server_url, api_token)
        _SHARED_CLIENTS[key] = client
        while len(_SHARED_CLIENTS) > _SHARED_MAX:
            _SHARED_CLIENTS.pop(next(iter(_SHARED_CLIENTS))).close()
        return client


def drop_shared_clients() -> int:
    """Closes and forgets every shared client (idle trim, config change); returns how many there were."""
    with _SHARED_LOCK:
        clients = list(_SHARED_CLIENTS.values())
        _SHARED_CLIENTS.clear()
    for client in clients:
        with contextlib.suppress(Exception):  # a half-broken client must not block the trim
            client.close()
    return len(clients)


class VaultClient:
    def __init__(self, server_url: str = 'http://localhost:8000', api_token: str | None = None):
        self.server_url = server_url.rstrip('/')
        self.session = requests.Session()
        self.locked = type(api_token).__name__ == "Locked"
        if self.locked:
            api_token = None
            self.session.request = self._refuse_while_locked  # type: ignore[method-assign]
        self.insecure = transport.refusal(self.server_url) if api_token else None
        if self.insecure:
            api_token = None
            self.session.request = self._refuse_insecure  # type: ignore[method-assign]
        if api_token:
            self.session.headers["Authorization"] = f"Bearer {api_token}"
        # Many commands call the session directly; an ended plan must read the same from all of them.
        self.session.hooks["response"].append(self._refuse_unplanned)
        self._timeout = _default_timeout()

    def _refuse_while_locked(self, *args, **kwargs):
        raise AccountLockedError("This account is locked: run `av account unlock` first.")

    def _refuse_insecure(self, *args, **kwargs):
        raise InsecureTransportError(self.insecure)

    def _refuse_unplanned(self, resp: "requests.Response", **_kwargs) -> None:
        if resp.status_code == 403:
            self._raise_for_auth(resp)

    def _raise_for_auth(self, resp: "requests.Response") -> None:
        if resp.status_code == 403:
            try:
                detail = resp.json().get("detail")
            except (ValueError, AttributeError):
                detail = None
            if isinstance(detail, dict) and detail.get("error") == "in_trash":
                raise InTrashError(f"{detail.get('what')} is in the trash; restore it with `av trash restore`.")
            if isinstance(detail, dict) and detail.get("error") == "policy_denied":
                raise PolicyDeniedError(f"Refused by a company rule: {detail.get('reason')}")
            if isinstance(detail, dict) and detail.get("error") == "plan_required":
                reason = detail.get("reason")
                hints.show(reason)
                raise PlanRequiredError(f"Refused: {_PLAN_REASONS.get(reason, reason)} (see `av billing status`)")
        if resp.status_code == 401:
            raise AuthenticationError(
                "Server rejected the request (401) — this registry is protected and needs a "
                "valid access token."
            )

    def close(self) -> None:
        """Release the pooled HTTP connections held by the underlying Session."""
        self.session.close()

    def __enter__(self) -> "VaultClient":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def __del__(self) -> None:
        # Defensive cleanup for callers that don't use the context manager. Guarded because
        # __del__ can run during interpreter shutdown when attributes may already be gone.
        try:
            self.session.close()
        except Exception:
            pass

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

        from . import objstore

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
        from . import objstore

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

    def push_commit(self, commit_data: dict) -> bool:
        url = f"{self.server_url}/api/commits"
        try:
            resp = self.session.post(url, json=commit_data, timeout=self._timeout)
            self._raise_for_auth(resp)
            if resp.status_code == 201:
                return True
            if resp.status_code == 409:
                # A plain-text 409 means the same commit is already stored (idempotent success). A JSON
                # `commit_conflict` means the registry holds a different commit under this hash.
                try:
                    body = resp.json()
                except ValueError:
                    return True
                if isinstance(body, dict) and body.get("error") == "commit_conflict":
                    click.echo(f"Error pushing commit: the registry already holds a different commit with hash "
                               f"{str(commit_data.get('hash'))[:12]}; it stays queued.", err=True)
                    return False
                return True
            if resp.status_code == 422:
                click.echo(f"Error pushing commit: the registry refused it: {resp.text[:300]}", err=True)
            return False
        except requests.exceptions.RequestException as e:
            click.echo(f"Error pushing commit: {e}", err=True)
            return False

    def get_commit(self, commit_hash: str) -> dict | None:
        url = f"{self.server_url}/api/commits/{commit_hash}"
        try:
            resp = self.session.get(url, timeout=self._timeout)
            self._raise_for_auth(resp)
            if resp.status_code == 200:
                return resp.json()
            return None
        except requests.exceptions.RequestException:
            return None

    def update_ref(self, ref_name: str, commit_hash: str, expected_hash: str | None = None, create: bool = False) -> bool:
        """Advances `ref_name` to `commit_hash`. `expected_hash` (optional) requests
        compare-and-swap; a lost race (server returns 409) raises `RefRaceError` rather
        than a bare False, so it's distinguishable from an ordinary network failure. A branch
        the registry doesn't have yet is created, whatever `expected_hash` says."""
        url = f"{self.server_url}/api/refs/{ref_name}"
        payload: dict = {"commit_hash": commit_hash}
        if expected_hash is not None:
            payload["expected_hash"] = expected_hash
        if create:
            payload["create"] = True
        try:
            resp = self.session.put(url, json=payload, timeout=self._timeout)
            self._raise_for_auth(resp)
            if resp.status_code == 409:
                detail = {}
                try:
                    detail = resp.json().get("detail") or {}
                except ValueError:
                    pass
                if expected_hash is not None and detail.get("error") == "ref_race" and detail.get("current") is None:
                    # A new branch: its parent is on another one. `create` keeps a second writer from being overwritten.
                    return self.update_ref(ref_name, commit_hash, create=True)
                raise RefRaceError(ref_name, detail.get("current"), expected_hash or "")
            return resp.status_code == 200
        except requests.exceptions.RequestException:
            return False

    def put_tag(self, ref_name: str, commit_hash: str, meta: dict | None = None, force: bool = False) -> str:
        """Creates/moves tag ref `<project>/tags/<name>`. Returns "ok", "exists" (a tag at
        another commit and no `force`), "unreachable" or "error"."""
        payload: dict = {"commit_hash": commit_hash, "kind": "tag", "force": force}
        if meta:
            payload["meta"] = meta
        try:
            resp = self.session.put(f"{self.server_url}/api/refs/{ref_name}", json=payload, timeout=self._timeout)
            self._raise_for_auth(resp)
        except requests.exceptions.RequestException:
            return "unreachable"
        if resp.status_code == 200:
            return "ok"
        if resp.status_code == 409:
            try:
                if (resp.json().get("detail") or {}).get("error") == "tag_exists":
                    return "exists"
            except ValueError:
                pass
        return "error"

    def delete_tag(self, ref_name: str) -> str:
        """Deletes tag ref `ref_name`: "ok", "gone" (already absent), "unreachable" or "error"."""
        try:
            resp = self.session.delete(f"{self.server_url}/api/refs/{ref_name}", timeout=self._timeout)
            self._raise_for_auth(resp)
        except requests.exceptions.RequestException:
            return "unreachable"
        return {200: "ok", 404: "gone"}.get(resp.status_code, "error")

    def get_ref_full(self, ref_name: str) -> dict | None:
        """{"ref", "commit_hash", "kind", "meta"} or None."""
        try:
            resp = self.session.get(f"{self.server_url}/api/refs/{ref_name}", timeout=self._timeout)
            self._raise_for_auth(resp)
            return resp.json() if resp.status_code == 200 else None
        except requests.exceptions.RequestException:
            return None

    def list_tags(self, project_id: str) -> dict:
        """{ref_name: commit_hash} of the project's tags (empty on an older registry)."""
        try:
            resp = self.session.get(f"{self.server_url}/api/refs", params={"project_id": project_id, "kind": "tag", "limit": 5000},
                                    timeout=self._timeout)
            self._raise_for_auth(resp)
            if resp.status_code != 200:
                return {}
            # An older registry ignores `kind` and lists branches: keep only `<project>/tags/...` names.
            return {k: v for k, v in (resp.json() or {}).items()
                    if isinstance(v, str) and k.split("/")[1:2] == ["tags"]}
        except requests.exceptions.RequestException:
            return {}

    def get_ref(self, ref_name: str) -> str | None:
        url = f"{self.server_url}/api/refs/{ref_name}"
        try:
            resp = self.session.get(url, timeout=self._timeout)
            self._raise_for_auth(resp)
            if resp.status_code == 200:
                return resp.json().get("commit_hash")
            return None
        except requests.exceptions.RequestException:
            return None

    def list_refs(self, project_id: str | None = None) -> dict:
        """{ref_name: commit_hash}, optionally scoped to one project's refs. Complete:
        the server pages this endpoint since V1.6.3 (default 1000, max 5000 per call),
        so a registry with more refs than one page is walked with `offset` until a short
        page comes back -- callers still get the whole mapping. An older server without
        paging ignores the params and returns everything in the first call."""
        url = f"{self.server_url}/api/refs"
        page_size = 5000
        merged: dict = {}
        offset = 0
        try:
            while True:
                params: dict = {"limit": page_size, "offset": offset}
                if project_id:
                    params["project_id"] = project_id
                resp = self.session.get(url, params=params, timeout=self._timeout)
                self._raise_for_auth(resp)
                if resp.status_code != 200:
                    return merged
                page = resp.json() or {}
                merged.update(page)
                if len(page) < page_size:
                    return merged
                offset += page_size
        except requests.exceptions.RequestException as e:
            click.echo(f"Error listing refs: {e}", err=True)
            return merged

    # V1.5.0: several real call sequences (a commit's own flush-then-check, and
    # materialize_file's per-shard reassembly loop) call server_available() several times
    # within a fraction of a second of each other -- each one a real 2s-timeout-capable HTTP
    # round trip. A 1s per-instance TTL cache turns those into one real probe; it's imper-
    # ceptible to every other caller (nearly all of which call this at most once per command).
    _SERVER_AVAILABLE_CACHE_TTL = 1.0

    def server_available(self) -> bool:
        if self.locked:
            self._refuse_while_locked()
        if self.insecure:
            self._refuse_insecure()
        now = time.monotonic()
        cached = getattr(self, "_server_available_cache", None)
        if cached is not None:
            value, checked_at = cached
            if now - checked_at < self._SERVER_AVAILABLE_CACHE_TTL:
                return value
        # /api/health is always exempt from auth, deliberately — this probe must keep
        # working with zero credentials so callers can ask "is the server up" before
        # anyone has a token configured. Timeout deliberately stays a short fixed 2s
        # (not self._timeout/AV_HTTP_TIMEOUT) -- this is a liveness probe, not a transfer.
        url = f"{self.server_url}/api/health"
        try:
            resp = self.session.get(url, timeout=2)
            value = resp.status_code == 200
            if value:
                try:
                    self._encodings = frozenset(resp.json().get("object_encodings") or ())
                except (ValueError, AttributeError):
                    self._encodings = frozenset()
        except requests.exceptions.RequestException:
            value = False
        self._server_available_cache = (value, now)
        return value

    def report_run_policy_outcome(self, run_id: str, decision: str, rule: str | None) -> bool:
        """Best-effort telemetry: records a promote()/enforce_policy() decision against the
        active run. Never raises — a False return is a no-op, never a block on the
        promotion/merge itself."""
        url = f"{self.server_url}/api/runs/{run_id}/policy-outcome"
        try:
            resp = self.session.post(url, json={"decision": decision, "rule": rule}, timeout=self._timeout)
            return resp.status_code == 200
        except requests.exceptions.RequestException:
            return False

    def run_gc(self) -> dict | None:
        """Trigger garbage collection on the remote server. Known to run slow (a full
        mark-and-sweep over the whole registry) -- a longer read timeout than the module
        default, not affected by AV_HTTP_TIMEOUT."""
        url = f"{self.server_url}/api/admin/gc"
        try:
            resp = self.session.post(url, timeout=(self._timeout[0], 300.0))
            self._raise_for_auth(resp)
            if resp.status_code == 200:
                return resp.json()
            return None
        except requests.exceptions.RequestException as e:
            click.echo(f"Error running GC: {e}", err=True)
            return None

    def fetch_all_refs(self) -> dict:
        url = f"{self.server_url}/api/sync/refs"
        refs = {}
        offset = 0
        limit = 1000
        while True:
            try:
                resp = self.session.get(url, params={"limit": limit, "offset": offset}, timeout=self._timeout)
                self._raise_for_auth(resp)
                if resp.status_code == 200:
                    data = resp.json()
                    refs.update(data.get("refs", {}))
                    next_offset = data.get("next_offset")
                    if next_offset is None:
                        break
                    offset = next_offset
                else:
                    break
            except requests.exceptions.RequestException as e:
                click.echo(f"Error syncing refs: {e}", err=True)
                break
        return refs

    def list_projects(self) -> list[dict]:
        """Every project that has pushed to this registry: {project_id, project_name,
        commit_count, last_push} rows. Empty list on any failure."""
        url = f"{self.server_url}/api/projects"
        try:
            resp = self.session.get(url, timeout=self._timeout)
            self._raise_for_auth(resp)
            if resp.status_code == 200:
                return resp.json().get("projects", [])
            return []
        except requests.exceptions.RequestException as e:
            click.echo(f"Error listing projects: {e}", err=True)
            return []

    def list_commits(self, project_id: str, limit: int = 500, offset: int = 0,
                     include_layers: bool = False) -> dict | None:
        """One page of a project's commits, newest first. `include_layers=True` attaches
        each commit's fully-resolved tree so clones are self-sufficient offline."""
        url = f"{self.server_url}/api/commits"
        try:
            resp = self.session.get(url, params={
                "project_id": project_id,
                "limit": limit,
                "offset": offset,
                "include_layers": "true" if include_layers else "false",
            }, timeout=self._timeout)
            self._raise_for_auth(resp)
            if resp.status_code == 200:
                return resp.json()
            return None
        except requests.exceptions.RequestException as e:
            click.echo(f"Error listing commits: {e}", err=True)
            return None
