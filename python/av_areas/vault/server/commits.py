"""Part of the registry server: commits."""


import hashlib
import json
import os
import re
import zlib
from typing import Any, Dict, List, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from av_server.models import DBCommit, DBRun, DBRunCommit, utcnow_naive
from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy.exc import IntegrityError
from fastapi.responses import JSONResponse
from av_server.services.limits import MAX_MESSAGE_LEN, MAX_METRICS, MAX_TAGS, MAX_TAG_LEN, MAX_TREE_ENTRIES, VERIFY_COMMIT_HASH
from av_server.services.trees import _HEX64, _full_parents, _payload_out, _signature_out, build_merkle_tree, json_problem, resolve_tree, tree_problem, _summarize_tree_diff
from av_server.audit import request_audit as _audit
from av_server.services.store import _cas_tenant_id, storage
from av_server.services.events import _detect_commit_anomalies, _emit_event
from av_server import alerts, authz as authz_module, trash
from datetime import datetime, timezone
from av_server.database import get_session
from sqlalchemy import select
from fastapi import APIRouter


router = APIRouter()


# ---------------------------------------------------------------------------
# Commits
# ---------------------------------------------------------------------------

def _expected_commit_hash(commit_data: Dict[str, Any]) -> str:
    """The hash the client computed: sha256 of the canonical payload, which excludes the hash and signature
    fields it adds afterwards. The one canonicalization is the CLI's (`signing.canonical_commit_bytes`)."""
    from av_core.signing import canonical_commit_bytes

    payload = {k: v for k, v in commit_data.items() if k not in ("hash", "signature")}
    return hashlib.sha256(canonical_commit_bytes(payload)).hexdigest()


def _commit_payload(commit_data: Dict[str, Any], commit_hash: str) -> Optional[bytes]:
    """The hashed bytes of a commit, compressed; None when they don't reproduce `commit_hash` (nothing to vouch for)."""
    from av_core.signing import canonical_commit_bytes

    data = canonical_commit_bytes({k: v for k, v in commit_data.items() if k not in ("hash", "signature")})
    return zlib.compress(data, 6) if hashlib.sha256(data).hexdigest() == commit_hash else None


def _commit_conflicts(existing: DBCommit, data: Dict[str, Any], message: str, tags: list, metrics: dict,
                      project_id: str) -> bool:
    """True when a pushed commit shares a stored commit's hash but not its content (the fields the server keeps verbatim)."""
    return (
        message != (existing.message or "")
        or list(data.get("parents") or []) != _full_parents(existing.parent_hash, existing.extra_parents)
        or list(tags) != list(existing.tags or [])
        or metrics != dict(existing.metrics or {})
        or project_id != existing.project_id
    )


@router.post("/api/commits")
async def push_commit(
    request: Request, commit_data: Dict[str, Any], db: AsyncSession = Depends(get_session)
) -> Response:
    commit_hash = commit_data.get("hash", "")
    if not isinstance(commit_hash, str) or not re.match(r"^[a-f0-9]{64}$", commit_hash):
        raise HTTPException(status_code=400, detail="Invalid commit hash format")

    existing = (await db.execute(select(DBCommit).where(DBCommit.hash == commit_hash))).scalar_one_or_none()

    # Reject oversized/abusive payloads before doing any DB work (the endpoint is otherwise
    # unauthenticated; without bounds a single request could store an unbounded tree/metrics
    # blob). These limits are generous for real ML repos but cap pathological input.
    raw_tree = commit_data.get("tree", {})
    if not isinstance(raw_tree, dict) or len(raw_tree) > MAX_TREE_ENTRIES:
        raise HTTPException(status_code=422, detail="Commit tree too large or malformed")
    metrics = commit_data.get("metrics", {})
    if not isinstance(metrics, dict) or len(metrics) > MAX_METRICS:
        raise HTTPException(status_code=422, detail="Too many metrics or malformed")
    if json_problem(metrics):
        raise HTTPException(status_code=422, detail=f"Metrics {json_problem(metrics)}")
    tags = commit_data.get("tags", [])
    if not isinstance(tags, list) or len(tags) > MAX_TAGS or any(
        not isinstance(t, str) or len(t) > MAX_TAG_LEN for t in tags
    ):
        raise HTTPException(status_code=422, detail="Too many/oversized tags or malformed")
    message = commit_data.get("message", "") or ""
    if not isinstance(message, str) or len(message) > MAX_MESSAGE_LEN:
        raise HTTPException(status_code=422, detail="Commit message too long")
    parents_in = commit_data.get("parents", [])
    if not isinstance(parents_in, list) or len(parents_in) > 1_000 or any(
        not isinstance(p, str) or not _HEX64.match(p) for p in parents_in
    ):
        raise HTTPException(status_code=422, detail="Invalid parents")

    # Fall back to a single "legacy" bucket rather than rejecting the push outright, so
    # an older client that hasn't picked up the project_id backfill still syncs.
    project_id = commit_data.get("project_id") or "legacy"
    project_name = commit_data.get("project_name") or "Legacy / Unknown"
    if not isinstance(project_id, str) or len(project_id) > 128 or not isinstance(project_name, str) or len(project_name) > 200:
        raise HTTPException(status_code=422, detail="Invalid project_id/project_name")

    # Support both new flat-tree and legacy {code:{}, artifacts:{}} formats
    if "code" in raw_tree or "artifacts" in raw_tree:
        # Flatten legacy format into unified dict
        code, artifacts = raw_tree.get("code", {}), raw_tree.get("artifacts", {})
        if not isinstance(code, dict) or not isinstance(artifacts, dict):
            raise HTTPException(status_code=422, detail="Commit tree too large or malformed")
        flat_tree: Dict[str, Any] = {}
        for path, h in code.items():
            flat_tree[path] = {"hash": h, "size": 0, "type": "code"}
        for path, info in artifacts.items():
            flat_tree[path] = info
        raw_tree = flat_tree
    why = tree_problem(raw_tree)
    if why:
        raise HTTPException(status_code=422, detail=f"Invalid commit tree: {why}")

    # The registry recomputes the hash from the payload instead of trusting the claimed one. A restore from an
    # archive (admin only) carries rows the server re-serialised, which cannot reproduce the original bytes.
    restoring = request.headers.get("x-av-restore") == "1" and authz_module.has_scope(
        getattr(request.state, "scopes", None) or ["*"], "admin")
    if VERIFY_COMMIT_HASH and os.environ.get("AV_VERIFY_COMMIT_HASH", "1") != "0" and not restoring:
        expected = _expected_commit_hash(commit_data)
        if expected != commit_hash:
            raise HTTPException(status_code=422, detail={"error": "commit_hash_mismatch", "expected": expected})

    if existing is not None:
        if not restoring and _commit_conflicts(existing, commit_data, message, tags, metrics, project_id):
            return JSONResponse(status_code=409, content={"error": "commit_conflict", "hash": commit_hash})
        return Response(status_code=409, content="Commit already exists")
    if await trash.project_is_trashed(db, project_id):
        raise trash.refuse(project_id)

    # Persist the author-supplied commit time rather than the insert time, otherwise
    # commits flushed late from the client's pending-push queue would sort as "newest"
    # in the dashboard despite being authored earlier. Fall back to now() if absent/invalid.
    commit_ts = None
    raw_ts = commit_data.get("timestamp")
    if raw_ts:
        try:
            parsed = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
            # Store naive UTC to stay consistent with the model's utcnow() default column.
            commit_ts = parsed.astimezone(timezone.utc).replace(tzinfo=None) if parsed.tzinfo else parsed
        except (ValueError, TypeError):
            commit_ts = None

    try:
        root_tree_hash = await build_merkle_tree(db, raw_tree, _cas_tenant_id(request))
        parents: List[str] = commit_data.get("parents", [])
        # Merge commits carry parents[1:] in extra_parents (JSON string); parent_hash
        # stays parents[0] for backward compatibility with single-parent-only consumers.
        extra_parents = json.dumps(parents[1:]) if len(parents) > 1 else None
        # An authenticated user pushing with the default "anonymous" author gets their
        # username stamped; explicit client-set authors (AV_AUTHOR) are respected.
        author = commit_data.get("author", "anonymous")
        username = getattr(request.state, "username", None)
        if author == "anonymous" and username:
            author = username
        new_commit = DBCommit(
            hash=commit_hash,
            message=commit_data.get("message", ""),
            author=author,
            parent_hash=parents[0] if parents else None,
            extra_parents=extra_parents,
            root_tree_hash=root_tree_hash,
            payload=_commit_payload(commit_data, commit_hash),
            tags=tags,
            metrics=metrics,
            project_id=project_id,
            project_name=project_name,
        )
        # The client's signature blob rides along verbatim so `av verify` keeps working
        # on cloned/pulled copies, not just in the authoring repo.
        raw_signature = commit_data.get("signature")
        if isinstance(raw_signature, dict):
            new_commit.signature = json.dumps(raw_signature, sort_keys=True)
        env_id = commit_data.get("env_snapshot_id")
        if isinstance(env_id, str) and re.match(r"^[a-f0-9]{64}$", env_id):
            new_commit.env_snapshot_id = env_id
        if commit_ts is not None:
            new_commit.timestamp = commit_ts
        db.add(new_commit)
        await db.flush()

        # --- v1.2.0: run linkage + event + audit -------------------------------
        run_id = commit_data.get("run_id")
        if run_id:
            run_row = (await db.execute(select(DBRun).where(DBRun.id == run_id))).scalar_one_or_none()
            if not run_row:
                # Lazy-create: a run the server hasn't seen yet (client registered
                # offline) is created in 'created' state and linked immediately.
                run_row = DBRun(
                    id=run_id, project_id=project_id,
                    created_by=username or author,
                    metrics_summary=dict(metrics) if isinstance(metrics, dict) else {},
                    created_at=utcnow_naive(),
                )
                db.add(run_row)
            else:
                if isinstance(metrics, dict) and metrics:
                    merged = dict(run_row.metrics_summary or {})
                    merged.update(metrics)
                    run_row.metrics_summary = merged
                run_row.updated_at = utcnow_naive()
            # A commit carrying env_snapshot_id back-fills the linked run's pointer when
            # the run doesn't have one yet (first-link wins).
            env_snapshot_id = commit_data.get("env_snapshot_id")
            if env_snapshot_id and not run_row.env_snapshot_id:
                run_row.env_snapshot_id = str(env_snapshot_id)
            db.add(DBRunCommit(run_id=run_id, commit_hash=commit_hash))

        await _emit_event(db, project_id, "commit", {
            "hash": commit_hash,
            "message": new_commit.message,
            "author": author,
            "run_id": run_id,
        })
        await _detect_commit_anomalies(db, project_id, commit_hash, metrics,
                                       parents[0] if parents else None, root_tree_hash)
        await alerts.on_commit(db, new_commit.tenant_id, project_id, commit_hash, metrics,
                               parents[0] if parents else None)
        _audit(db, username, "commit.push", project_id,
               {"hash": commit_hash, "message": new_commit.message}, status_code=201)

        await db.commit()
        return Response(status_code=201)
    except IntegrityError as exc:
        await db.rollback()
        # An IntegrityError here is NOT necessarily "this commit hash already exists" --
        # it can equally be a FK violation on an object the client hasn't uploaded yet.
        # Blindly mapping every IntegrityError to 409 (idempotent-success to the client)
        # would silently drop a commit that never actually landed. Re-check what actually
        # happened before deciding the response.
        recheck = await db.execute(select(DBCommit).where(DBCommit.hash == commit_hash))
        if recheck.scalar_one_or_none():  # pragma: no cover - needs two concurrent inserts of the same commit hash
            return Response(status_code=409, content="Commit already exists")
        raise HTTPException(
            status_code=500,
            detail=(
                "Commit references an object or tree that violates a database constraint "
                f"(commit not stored — are all objects uploaded first?): {exc}"
            ),
        )
    except Exception as exc:
        await db.rollback()
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/api/commits/{hash}")
async def get_commit(
    hash: str, db: AsyncSession = Depends(get_session)
) -> dict:
    if not re.match(r"^[a-f0-9]{64}$", hash):
        raise HTTPException(status_code=400, detail="Invalid hash format")
    result = await db.execute(select(DBCommit).where(DBCommit.hash == hash))
    commit = result.scalar_one_or_none()
    if not commit:
        # Fallback: try local CAS file storage (backward compat)
        local = storage.get_commit(hash)
        if local:
            return local
        raise HTTPException(status_code=404, detail="Commit not found")

    tree_data = await resolve_tree(db, commit.root_tree_hash) if commit.root_tree_hash else {}

    return {
        "hash": commit.hash,
        "message": commit.message,
        "author": commit.author,
        "timestamp": commit.timestamp.isoformat() if commit.timestamp else None,
        "parent_hash": commit.parent_hash,
        "parents": _full_parents(commit.parent_hash, commit.extra_parents),
        "root_tree_hash": commit.root_tree_hash,
        "payload": _payload_out(commit.payload),
        "tags": commit.tags or [],
        "metrics": commit.metrics or {},
        "tree": tree_data,
        "project_id": commit.project_id,
        "project_name": commit.project_name,
        "signature": _signature_out(commit.signature),
        "env_snapshot_id": commit.env_snapshot_id,
    }


@router.get("/api/commits/{base_hash}/diff/{target_hash}")
async def get_commit_diff(
    base_hash: str, target_hash: str, db: AsyncSession = Depends(get_session)
) -> dict:
    """The semantic diff between any two commits, server-side. Feeds the WebUI's
    arbitrary two-commit weight-diff compare, via the same `_summarize_tree_diff()` the
    run-summary endpoint uses -- one implementation, two call sites."""
    for h in (base_hash, target_hash):
        if not re.match(r"^[a-f0-9]{64}$", h):
            raise HTTPException(status_code=400, detail="Invalid hash format")

    async def _tree_of(h: str) -> dict:
        result = await db.execute(select(DBCommit).where(DBCommit.hash == h))
        commit = result.scalar_one_or_none()
        if not commit:
            raise HTTPException(status_code=404, detail=f"Commit not found: {h}")
        return await resolve_tree(db, commit.root_tree_hash) if commit.root_tree_hash else {}

    old_tree = await _tree_of(base_hash)
    new_tree = await _tree_of(target_hash)
    summary = _summarize_tree_diff(old_tree, new_tree)
    summary["base"] = base_hash
    summary["target"] = target_hash
    return summary
