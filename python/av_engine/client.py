import contextlib
import os
import threading
import time
import click
import requests

from av_engine import transport
from av_engine import hints
from av_engine.client_objects import ObjectCalls
from av_engine.exceptions import InsecureTransportError
from av_engine.refusals import (  # noqa: F401 -- callers catch them through this module
    AuthenticationError as AuthenticationError,
    PlanRequiredError as PlanRequiredError,
    InTrashError as InTrashError,
    PolicyDeniedError as PolicyDeniedError,
    AccountLockedError as AccountLockedError,
    RefRaceError as RefRaceError,
    ObjectIntegrityError as ObjectIntegrityError,
    _PLAN_REASONS as _PLAN_REASONS,
)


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


class VaultClient(ObjectCalls):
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
