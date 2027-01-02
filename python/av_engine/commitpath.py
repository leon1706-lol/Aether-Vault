"""THE single commit writer: every commit of the command line, SDK, watcher and plugins goes through here."""
from __future__ import annotations

from typing import TYPE_CHECKING
import hashlib
import json
import os
from pathlib import Path

import click

from av_engine import journal
from av_engine.index import Index
from .envsnapshot import load_env_snapshot
from .exceptions import AetherVaultException, BadMetricError
from .fsutil import RepoLock, atomic_write_json, replaying
from .pending import (
    flush_pending_push, load_pending_push, queue_pending_push, remove_pending_push, save_pending_push, upload_commit_objects,
)
from .repo import ORIGIN, commit_author, configured_remote, load_config, resolve_remote
from .threads import _get_aether_core, logger

if TYPE_CHECKING:
    from av_engine.client import VaultClient


def _persist_natively(repo_root: Path, commit_data: dict, ref: str | None, action: str, queue: list) -> bool:
    """Journal record, commit file, queue, ref and reflog through the C++ writer the native launcher uses. False when
    it cannot (no extension, a detached HEAD, a damaged queue): the Python writer below then does or reports it."""
    core = _get_aether_core()
    if core is None or not hasattr(core, "persist_commit") or not ref or not ref.startswith("refs/heads/"):
        return False
    try:
        core.persist_commit(str(repo_root), commit_data["hash"], json.dumps(commit_data, separators=(",", ":")),
                            json.dumps(commit_data, indent=2), ref, action,
                            [(entry["ref_name"], entry["remote"]) for entry in queue])
    except (RuntimeError, OSError, TypeError, ValueError):
        return False
    return True


def _finalize_commit(
    repo_root: Path,
    cfg: dict,
    client: "VaultClient",
    *,
    commit_data: dict,
    tree: dict,
    ref_path: Path | None,
    head_path: Path,
    idx: Index,
    tags: tuple = (),
    metrics: dict | None = None,
    result_sink=None,
    defer_upload: bool = False,
    outcome_sink=None,
    changed_paths: set[str] | None = None,
    on_persisted=None,
    batch: list | None = None,
) -> str:
    """Everything `av commit` does after its tree snapshot and parents are resolved: hash
    the payload deterministically over sorted JSON, persist atomically (commit object
    before ref move), advance the branch ref, clear staged flags, and push to the
    registry with the standard offline-queue fallbacks. Shared by `av merge` so its
    two-parent commits go through the exact same code path.

    `changed_paths`, if given, scopes upload_commit_objects to just those tree entries
    instead of the whole tree (V1.5.0 perf work) -- an O(commit size) upload instead of
    O(repo size). ONLY `commit_staged` passes this (the staged set it captures itself,
    BEFORE `idx.clear_staged()` below wipes every entry's staged flag -- capturing it here
    from `idx` would be wrong, since `idx.clear_staged()` runs unconditionally below and,
    for a caller like the merge in `av_areas/vault/service/merging.py`, the passed-in `idx` was already re-loaded
    fresh from disk with nothing staged by the time it reaches this function). Leave this
    None for any caller that can't state its own changed set with full confidence --
    `upload_commit_objects` then falls back to its safe, if slower, full-tree scan.

    The commit is queued BEFORE its ref moves and leaves the queue only once delivered, so a
    process killed at any point never strands it: a ref pointing at a commit `av push` doesn't
    know about would never reach the server, and later commits upload only their own changes.
    `on_persisted` runs once the local state is durable, before any network call.

    With `batch`, the finished payload is only appended to it: `import_history` writes a whole batch with one fsync,
    moves no branch and uploads nothing.
    """
    metrics = metrics or {}
    message = commit_data.get("message", "")

    # V1.6.0 (WS2.6): hash over the SAME canonicalization `sign_payload`/`verify_signature`
    # use (`signing.canonical_commit_bytes` -> `casobj.canonical_bytes`), instead of a second,
    # ad-hoc `json.dumps(commit_data, sort_keys=True)` reimplementation of the identical
    # sorted-keys rule -- one canonicalization implementation, not two that could drift (the
    # same reasoning as WS4.1's single `CdcCutter`). Byte-identical to the old inline call:
    # `commit_data` has neither `hash` nor `signature` yet, so `exclude=("signature",)` is a
    # no-op here, and this commit's own `timestamp` (just set, always tz-aware UTC isoformat)
    # round-trips unchanged through `canonical_commit_bytes`'s normalization.
    from av_core.signing import canonical_commit_bytes, sign_payload

    commit_hash = hashlib.sha256(canonical_commit_bytes(commit_data)).hexdigest()
    commit_data["hash"] = commit_hash

    # --- Signed commits: auto-sign when an ed25519 key is configured ---
    # Signature covers the canonical sorted-keys JSON including the hash just computed,
    # excluding the signature itself. Best-effort: never blocks or fails a commit.
    try:
        signature = sign_payload(commit_data, repo_root)
        if signature:
            commit_data["signature"] = signature
    except Exception as exc:  # pragma: no cover - defensive; sign_payload swallows its own
        logger.warning("commit signing skipped: %s", exc)

    # Large new objects are stored compressed from here on; the raw bytes and the object id never change.
    from av_engine import objstore

    objstore.compress_tree_objects(repo_root, tree, changed_paths)
    if batch is not None:
        batch.append(commit_data)
        return commit_hash

    # Refs are namespaced as "<project_id>/<branch>" on the shared registry so two projects
    # can each have a branch named "main" without overwriting each other's ref.
    branch_name = ref_path.relative_to(repo_root / ".av" / "refs" / "heads").as_posix() if ref_path else None
    remote_ref_name = f"{cfg['project_id']}/{branch_name}" if ref_path else None

    # --- Persist locally ---
    local_only = configured_remote(cfg) is None  # nothing to queue or upload until a remote is added
    cloud = (cfg.get("remotes") or {}).get("cloud") or {}
    cloud_copy = bool(cloud.get("sync") and cloud.get("url") != cfg.get("remote_url", "").rstrip("/"))
    queue = [{"ref_name": remote_ref_name, "remote": remote}
             for remote, wanted in ((ORIGIN, not local_only), ("cloud", cloud_copy)) if wanted]
    ref = ref_path.relative_to(repo_root / ".av").as_posix() if ref_path else None
    with RepoLock(repo_root):
        if len(journal.read(repo_root)) >= journal.MAX_RECORDS:
            journal.checkpoint(repo_root)
        ref_file = repo_root / ".av" / (ref or "HEAD")
        old = ref_file.read_text(encoding="utf-8").strip() if ref_file.is_file() else ""
        action = f"commit: {(message or '').splitlines()[0][:72]}" if message else "commit"
        if not _persist_natively(repo_root, commit_data, ref, action, queue):
            record = {"commit": commit_data, "ref": ref, "old": old, "queue": queue}
            if queue:  # the whole queue too: a power cut may leave the rewritten file empty
                record["pending"] = load_pending_push(repo_root)
            journal.append(repo_root, record)
            # The journal now holds the commit durably; the files it describes are written without their own fsync.
            with replaying():
                atomic_write_json(repo_root / ".av" / "commits" / f"{commit_hash}.json", commit_data)
                for entry in queue:
                    queue_pending_push(repo_root, commit_hash, remote_ref_name, remote=entry["remote"])

                from av_engine import refs as _refs

                if ref:
                    _refs.write_ref(repo_root, ref, commit_hash, action)
                else:
                    _refs.set_head(repo_root, commit_hash, action)
        with replaying():
            idx.clear_staged()
    if on_persisted is not None:
        on_persisted()
    result = {
        "hash": commit_hash,
        "short": commit_hash[:7],
        "message": message,
        "tags": list(tags),
        "metrics": dict(metrics),
        "queued": False,
        "queued_reason": None,
    }

    def _queued(reason: str) -> None:
        result["queued"] = True
        result["queued_reason"] = reason

    if result_sink is None:
        click.secho(f"[{commit_hash[:7]}] {message}", fg="green")
        if tags:
            click.secho(f"  Tags: {', '.join(tags)}", fg="cyan")
        if metrics:
            click.secho(f"  Metrics: {metrics}", fg="cyan")
    # result_sink(result) itself is deferred to just before `return` (below) -- calling it
    # here, before push-or-queue runs, would freeze queued/queued_reason at their pre-push
    # defaults for every machine caller.

    # --- Push to remote if available ---
    # The parent this commit advances the ref FROM -- None for a ref's first-ever commit.
    # Passed as expected_hash below so a losing compare-and-swap race is detectable
    # instead of silently overwriting a concurrent agent's ref update.
    _parents = commit_data.get("parents") or []
    if len(_parents) == 2 and remote_ref_name:
        # Two-parent MERGE commit. parents[0] ("ours") is the default expected_hash, but
        # if it's still sitting in our OWN pending-push queue for this ref, it already
        # lost its own CAS race -- the server's ref is parents[1] ("theirs") instead, or
        # this merge's ref update would spuriously race against a state "ours" never reached.
        _still_queued = {
            e.get("commit_hash") for e in load_pending_push(repo_root)
            if e.get("ref_name") == remote_ref_name
        }
        expected_parent = _parents[1] if _parents[0] in _still_queued else _parents[0]
    else:
        expected_parent = _parents[0] if _parents else None

    from av_engine.client import AuthenticationError, RefRaceError

    refused = getattr(client, "insecure", None)
    if refused and not local_only:
        defer_upload = True
    if getattr(client, "locked", False) and not local_only:
        defer_upload, locked = True, True
    else:
        locked = False

    if not defer_upload and (not local_only or cloud_copy):  # deferred means no network at all, not even for older commits
        try:
            flush_pending_push(repo_root, client, skip={commit_hash})
        except AuthenticationError:
            pass  # still queued; this commit's own push attempt below still needs to happen

    if local_only:
        pass
    elif defer_upload:
        # High-frequency mode: skip every network attempt, queue directly. The commit is
        # fully durable locally; `av push` (or the next online commit) drains the queue.
        queue_pending_push(repo_root, commit_hash, remote_ref_name)
        _queued("account_locked" if locked else "insecure_transport" if refused else "upload_deferred")
        if result_sink is None and refused:
            click.secho(f"  Commit saved and queued. {refused}", fg="yellow")
        elif result_sink is None:
            click.secho("  Account locked — commit saved and queued (`av account unlock`, then `av push`)" if locked
                        else "  Upload deferred — queued for `av push`", fg="yellow")
    elif client.server_available():
        try:
            # Objects must reach the server before the commit -- upload_commit_objects()'s
            # return value is the only signal a real object-write failure ever produces.
            if not upload_commit_objects(repo_root, client, tree, only_paths=changed_paths):
                queue_pending_push(repo_root, commit_hash, remote_ref_name)
                _queued("object_upload_failed")
                if result_sink is None:
                    click.secho(
                        "  One or more objects failed to upload — commit queued for "
                        "retry (run `av push` later)", fg="yellow",
                    )
            elif client.push_commit(commit_data):
                ref_ok = True
                if remote_ref_name:
                    try:
                        ref_ok = client.update_ref(remote_ref_name, commit_hash,
                                                    expected_hash=expected_parent)
                    except RefRaceError as race:
                        # Another agent's commit landed on this ref first. The commit
                        # itself is already durable (content-addressed, never lost); only
                        # the ref pointer lost the race, so queue it like any network
                        # failure -- `av pull` on the next attempt surfaces the divergence.
                        ref_ok = False
                        winner_run_id = tip_run_id(repo_root, race.current)
                        result["ref_race"] = {
                            "ref": race.ref_name, "current": race.current,
                            "expected": race.expected,
                            "current_run_id": winner_run_id,
                            "remediation": ["av pull", "av push"],
                        }
                if ref_ok and len(_parents) == 2 and remote_ref_name:
                    # This merge just landed on the ref, superseding both parents as
                    # candidates for the ref's tip. A parent still sitting in pending_push
                    # can never legitimately become the ref's value again, so drop it now
                    # rather than have it retry-and-fail forever.
                    journal.checkpoint(repo_root)
                    still_pending = load_pending_push(repo_root)
                    remaining = [
                        e for e in still_pending
                        if not (e.get("ref_name") == remote_ref_name
                                and e.get("commit_hash") in _parents)
                    ]
                    if len(remaining) != len(still_pending):
                        save_pending_push(repo_root, remaining)
                if ref_ok:
                    remove_pending_push(repo_root, {commit_hash})
                else:
                    queue_pending_push(repo_root, commit_hash, remote_ref_name)
                    _queued("ref_race" if "ref_race" in result else "ref_update_failed")
                    if result_sink is None:
                        if "ref_race" in result:
                            who = f" (run {result['ref_race']['current_run_id']})" \
                                if result["ref_race"].get("current_run_id") else ""
                            click.secho(
                                f"  Another agent{who} updated "
                                f"'{branch_name or remote_ref_name}' "
                                "first — commit queued for retry (run `av pull` then `av push`)",
                                fg="yellow",
                            )
                        else:
                            click.secho("  Ref update failed — commit queued for retry (run `av push` later)", fg="yellow")
            else:
                queue_pending_push(repo_root, commit_hash, remote_ref_name)
                _queued("push_failed")
                if result_sink is None:
                    click.secho("  Push failed — commit queued for retry (run `av push` later)", fg="yellow")
        except AuthenticationError as refusal:
            # client.server_available() only proves the server is up (it's exempt from the
            # auth gate) — it does NOT prove this token is valid, so a bad/stale token surfaces
            # here as an exception instead of push_commit's normal False return. Queue exactly
            # like any other push failure — losing the commit because of a credential problem
            # specifically, vs. a network problem, would be an arbitrary distinction the user
            # shouldn't have to think about.
            queue_pending_push(repo_root, commit_hash, remote_ref_name)
            if getattr(refusal, "av_code", None) == "plan_required":
                _queued("plan_required")
                if result_sink is None:
                    click.secho(f"  {refusal} — commit kept and queued for `av push`", fg="yellow")
            else:
                _queued("auth_rejected")
                if result_sink is None:
                    click.secho(
                        "  Server rejected the access token — commit queued for retry "
                        "(run `av auth set-token <token>` then `av push`)",
                        fg="yellow",
                    )
    else:
        queue_pending_push(repo_root, commit_hash, remote_ref_name)
        _queued("server_unreachable")
        if result_sink is None:
            click.secho("  Server unreachable — commit queued for push (run `av push` later)", fg="yellow")

    if result_sink is not None:
        result["committed"] = True  # marker for the sink path; humans see the echo above
        result_sink(result)  # now reflects the FINAL queued/queued_reason/ref_race state
    # outcome_sink (v1.2.5) fires unconditionally, independent of result_sink/output mode —
    # it exists purely so callers can learn the final queued state to decide on an exit
    # code (EXIT_UNREACHABLE_QUEUED=13) WITHOUT also suppressing text-mode's human echoes,
    # which result_sink's "is not None" check is what controls.
    if outcome_sink is not None:
        outcome_sink(result)

    from av_engine import actionlog

    actionlog.record(repo_root, ["commit"], "commit", 0, [commit_hash])
    return commit_hash


def commit_staged(
    repo_root: Path,
    message: str,
    tags: tuple = (),
    metrics: dict | None = None,
    run_id: str | None = None,
    defer_upload: bool = False,
    result_sink=None,
    outcome_sink=None,
    idx: "Index | None" = None,
    repo_lock: "RepoLock | None" = None,
) -> str | None:
    """Commit whatever is currently staged — THE shared entry point.

    Callers: `av commit` (after flag parsing), `av watch` (auto-commits), and the
    av_sdk.Repo SDK. All of them get identical semantics because this is the only place
    that builds the payload and calls _finalize_commit (the historical single writer):
    deterministic hash over sorted JSON, atomic local persist, ref advance, and
    push-or-queue with offline resilience.

    `idx`, if given, is used as-is instead of a fresh `Index(repo_root)` load -- V1.5.0:
    lets `commit_scoped_paths` (the plugin seam) pass the exact in-memory `Index` it already
    scoped, saving a redundant read+reparse of the whole index file it just wrote seconds
    earlier. Every other caller omits it and gets the original always-fresh-load behavior.

    Returns the new commit hash, or None when nothing was staged.
    """
    from av_engine.client import VaultClient

    # Index, parents and ref are read and written under one lock, or two writers could share a
    # parent and one commit would vanish from history. Released before the network step. A caller
    # that read `idx` under its own `repo_lock` hands the lock over with it.
    lock = repo_lock or RepoLock(repo_root).acquire()
    try:
        if (repo_root / ".av" / "last_conflict.json").exists() or (repo_root / ".av" / "merge_state.json").exists():
            from av_engine import mergeflow

            if mergeflow.in_progress(repo_root):
                raise mergeflow.MergeFlowError(
                    "A merge is in progress: `av merge --continue` or `av merge --abort` first.")
        return _commit_staged_locked(
            repo_root, lock, message, tags, metrics, run_id, defer_upload, result_sink, outcome_sink, idx,
            VaultClient,
        )
    finally:
        lock.release()


def _commit_staged_locked(
    repo_root, lock, message, tags, metrics, run_id, defer_upload, result_sink, outcome_sink, idx, client_class,
) -> str | None:
    if idx is None:
        idx = Index(repo_root)
    staged_entries = idx.get_staged_entries()
    if not staged_entries and not idx.removed:
        return None
    # Captured here, not inside _finalize_commit -- see its changed_paths docstring for why
    # that would be unsafe for other callers (e.g. merge) sharing the same function.
    changed_paths = set(staged_entries.keys())
    cfg = load_config(repo_root)
    client = client_class(*resolve_remote(repo_root, cfg))

    tree: dict = {}
    for rel_path, e in idx.entries.items():
        tree[rel_path] = {
            "hash": e["hash"],
            "size": e["size"],
            "type": e["type"],
            "layers": e.get("layers", []),
            "chunks": e.get("chunks", []),
            **({"blocks": e["blocks"]} if e.get("blocks") else {}),
        }

    head_path = repo_root / ".av" / "HEAD"
    parents: list[str] = []
    ref_path = None
    if head_path.exists():
        head_content = head_path.read_text().strip()
        if head_content.startswith("ref: "):
            ref_path = repo_root / ".av" / head_content.split(": ", 1)[1]
            if ref_path.exists() and ref_path.read_text().strip():
                parents.append(ref_path.read_text().strip())
        else:
            parents.append(head_content)

    import datetime as _dt

    commit_data: dict = {
        "parents": parents,
        "author": commit_author(load_config(repo_root)),
        "timestamp": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "message": message,
        "tree": tree,
        "tags": list(tags),
        "metrics": metrics or {},
        # In the hashed payload so two projects can never collide on byte-identical
        # trees/messages/timestamps (registry keys commits by hash alone).
        "project_id": cfg["project_id"],
        "project_name": cfg["project_name"],
    }
    if run_id:
        commit_data["run_id"] = run_id
        tagged = f"run:{run_id}"
        if tagged not in commit_data["tags"]:
            commit_data["tags"] = commit_data["tags"] + [tagged]
            tags = tuple(commit_data["tags"])

    # v1.2.2 env snapshot/replay: when a snapshot exists, its content id rides the
    # hashed payload (so `av replay <commit>` can find it) and the linked run back-fills
    # env_snapshot_id server-side on first link. The snapshot OBJECT itself uploads via
    # the normal object flow inside upload_commit_objects().
    loaded_snapshot = load_env_snapshot(repo_root)
    if loaded_snapshot:
        commit_data["env_snapshot_id"] = loaded_snapshot[0]

    return _finalize_commit(
        repo_root, cfg, client,
        commit_data=commit_data, tree=tree, ref_path=ref_path, head_path=head_path,
        idx=idx, tags=tags, metrics=metrics or {},
        result_sink=result_sink, defer_upload=defer_upload, outcome_sink=outcome_sink,
        changed_paths=changed_paths, on_persisted=lock.release,
    )


class BranchMovedError(AetherVaultException):
    """The branch is not where the caller saw it: nothing was written."""


class NothingChangedError(AetherVaultException):
    """The changes leave the tree as it was: nothing to commit."""


def parse_metric_args(raw_metrics: tuple) -> dict:
    """THE shared `--metric key=value` parser: int, else float (`1e-05` included), else the raw
    string. A malformed entry or a non-finite number is refused, never silently dropped or kept
    as text a metric policy can't compare."""
    import math

    metrics: dict = {}
    for raw in raw_metrics:
        key, separator, value = raw.partition("=")
        key = key.strip()
        if not separator or not key:
            raise BadMetricError(f"--metric '{raw}' is not key=value.")
        try:
            metrics[key] = int(value)
            continue
        except ValueError:
            pass
        try:
            number = float(value)
        except ValueError:
            metrics[key] = value
            continue
        if not math.isfinite(number):
            raise BadMetricError(f"--metric '{raw}' is not a finite number.")
        metrics[key] = number
    return metrics


def capture_code_pointer(repo_root: Path) -> dict | None:
    """THE shared git code-provenance capture for `av run start`: {git_remote, git_sha,
    dirty}, or None when this isn't a git checkout or on any subprocess failure -- code
    provenance is best-effort, never a hard requirement."""
    import subprocess

    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo_root,
                             capture_output=True, text=True, timeout=10)
        sha = out.stdout.strip() or None
        if not sha:
            return None
        remote = subprocess.run(["git", "remote", "get-url", "origin"], cwd=repo_root,
                                capture_output=True, text=True, timeout=10
                                ).stdout.strip() or None
        dirty = bool(subprocess.run(["git", "status", "--porcelain"], cwd=repo_root,
                                    capture_output=True, text=True,
                                    timeout=10).stdout.strip())
        return {"git_remote": remote, "git_sha": sha, "dirty": dirty}
    except (OSError, subprocess.TimeoutExpired):
        return None


def resolve_run_id(repo_root: Path, explicit: str | None = None) -> str | None:
    """THE single run-id precedence rule — explicit argument > AV_RUN_ID env >
    .av/run.json state — used by every commit path so `AV_RUN_ID=<id> <any av command>`
    behaves identically everywhere. Env wins over state because it's the deliberate
    per-process override; state is the ambient "someone ran `av run start`" default.
    """
    if explicit:
        return explicit
    env_run_id = os.environ.get("AV_RUN_ID")
    if env_run_id:
        return env_run_id
    state_path = repo_root / ".av" / "run.json"
    if state_path.exists():
        try:
            return json.loads(state_path.read_text(encoding="utf-8")).get("run_id")
        except (OSError, json.JSONDecodeError):
            return None
    return None


def tip_run_id(repo_root: Path, commit_hash: str | None) -> str | None:
    """The run:<id> tag of a (local) commit, or None. Lets `_finalize_commit`'s ref-race
    path attribute a collision to a run, like `av pull`'s divergence message and
    `av merge`'s conflict message already do."""
    if not commit_hash:
        return None
    from av_engine import sync as _sync

    commit = _sync.load_local_commit(repo_root, commit_hash)
    for tag in (commit or {}).get("tags", []):
        if isinstance(tag, str) and tag.startswith("run:"):
            return tag.split(":", 1)[1]
    return None
