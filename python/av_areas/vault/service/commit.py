"""The commit of what is staged. The one commit writer is `av_engine.commitpath.commit_staged`.

`av commit` calls `commit_changes` directly, without the operation machinery, which would make it slower; the
operation holds no right, plan or policy check (a test keeps it so)."""
from __future__ import annotations

import math
import os
from pathlib import Path
from typing import TYPE_CHECKING

from av_core.errors import AVError
from av_engine import worktree
from av_engine.commitpath import commit_staged, parse_metric_args, resolve_run_id
from av_engine.fsutil import RepoLock
from av_engine.index import Index
from av_engine.repo import load_config, update_registry

if TYPE_CHECKING:
    from .. import contracts


def _repository(context) -> Path:
    from av_engine.callsite import repository  # not at the top: it loads the operation types, which `av commit` skips

    return repository(context)


def commit(request: contracts.Commit, context) -> dict:
    return commit_changes(_repository(context), request, context.extra.get("result_sink", lambda result: None))


def commit_changes(repo_root: Path, request, result_sink) -> dict:
    """`request` is a `contracts.Commit`; `result_sink` gets the recorded result, and with None it is printed."""
    with RepoLock(repo_root) as repo_lock:
        idx = Index(repo_root)
        load_config(repo_root)

        if request.stage_all:
            worktree.stage_tracked(repo_root, idx)
        staged = idx.get_staged_entries()
        if not staged and not idx.removed:
            raise AVError("nothing_to_commit", "Nothing to commit: stage files with `av add PATH` first",
                          {"reason": "nothing_to_commit"})

        # Run linkage: an active run (av run start / AV_RUN_ID) rides the commit payload so
        # the server can file it under the run without extra round trips.
        tags = request.tags
        run_id = resolve_run_id(repo_root)
        if run_id:
            tags = tuple(tags) + (f"run:{run_id}",) if f"run:{run_id}" not in tags else tags

        metrics: dict = parse_metric_args(request.metrics)
        for name, value in (request.values or {}).items():
            if isinstance(value, float) and not math.isfinite(value):
                raise AVError("validation", f"Metric '{name}' is not a finite number.")
            metrics[name] = value
        if request.sharpe is not None:
            metrics["sharpe"] = request.sharpe
        if request.drawdown is not None:
            metrics["drawdown"] = request.drawdown

        update_registry(repo_root, list(tags), metrics)

        # --no-upload (or AV_COMMIT_UPLOAD=0): high-frequency loops persist locally and let
        # `av push` drain later. The offline queue IS the mechanism -- no separate store.
        defer_upload = request.no_upload or os.environ.get("AV_COMMIT_UPLOAD", "").strip().lower() in (
            "0", "false", "off")

        # The queued state is captured in both output modes; `idx` is the index loaded above, so it is parsed once,
        # and `commit_staged` drops the lock before its network step.
        outcome: dict = {}
        head_hash = commit_staged(repo_root, request.message, tags=tags, metrics=metrics, run_id=run_id,
                                  defer_upload=defer_upload, result_sink=result_sink, outcome_sink=outcome.update,
                                  idx=idx, repo_lock=repo_lock)
    return {
        "committed": True,
        "hash": head_hash,
        "short": (head_hash or "")[:7],
        "message": request.message,
        "tags": list(tags),
        "metrics": metrics,
        "run_id": run_id,
        # Queued is a safe, complete local outcome, not a failure.
        "queued": outcome.get("queued", False),
        "queued_reason": outcome.get("queued_reason"),
        # Present only when queued_reason == "ref_race": the colliding run + remediation.
        "ref_race": outcome.get("ref_race"),
    }
