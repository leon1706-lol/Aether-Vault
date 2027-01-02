"""Runs: a run groups the commits of one training effort. `start` registers it with the registry when that answers and
always writes `.av/run.json`, so offline work keeps grouping; `AV_RUN_ID` feeds the same state."""
from __future__ import annotations

import json
import math
import uuid

from av_core.errors import AVError
from av_engine import remote
from av_engine.commitpath import capture_code_pointer, parse_metric_args, resolve_run_id
from av_engine.envsnapshot import load_env_snapshot
from av_engine.fsutil import atomic_write_text, read_json
from av_engine.repo import load_config

from .. import contracts

#: Relative difference between a training and an evaluation metric from which the gap is reported.
_GAP_THRESHOLD = 0.2


def _state_path(repo_root):
    return repo_root / ".av" / "run.json"


def _branch_policy_path(repo_root):
    return repo_root / ".av" / "branch_policy.json"


def register_run(repo_root, payload: dict) -> tuple[bool, dict | None]:
    """POST /api/runs; returns (registered, response_dict_or_None). Never raises."""
    client = remote.registry(repo_root)
    if not client.server_available():
        return False, None
    try:
        resp = remote.send(client, "post", "/api/runs", json=payload)
        if resp.status_code == 200:
            return True, resp.json()
    except Exception:
        pass
    return False, None


def _publish_actions(repo_root, client, run_id: str | None) -> str | None:
    """Publishes the agent action log under this run so `av replay-actions RUN_ID` works; best effort, offline = None."""
    from av_engine.actionlog import publish_action_log

    try:
        if not client.server_available():
            return None
        return publish_action_log(repo_root, client, load_config(repo_root)["project_id"], run_id)
    except Exception:
        return None


def start(request: contracts.StartRun, context) -> dict:
    repo_root = context.root
    cfg = load_config(repo_root)
    run_id = str(uuid.uuid4())
    code_pointer = capture_code_pointer(repo_root)
    # An already-captured snapshot links to the run at registration and in the local state.
    loaded_snapshot = load_env_snapshot(repo_root)
    env_snapshot_id = loaded_snapshot[0] if loaded_snapshot else None
    # A scoring run must be independently reproducible: without a pinned environment and code revision it is refused
    # here, not found out to be irreproducible later.
    if request.kind == "scoring":
        missing = []
        if not env_snapshot_id:
            missing.append("an env snapshot (`av env snapshot` first)")
        if not (code_pointer or {}).get("git_sha"):
            missing.append("a pinned code revision (must be a git checkout with a commit)")
        if missing:
            raise AVError("validation", "`--kind scoring` requires " + " and ".join(missing) + " — a scoring run must "
                                        "be independently reproducible.")
    snapshot = {"env_snapshot_id": env_snapshot_id} if env_snapshot_id else {}
    registered, _ = register_run(repo_root, {
        "id": run_id, "project_id": cfg["project_id"], "name": request.name,
        "parent_run_id": request.parent_run_id, "code_pointer": code_pointer,
        "kind": request.kind, "improver_id": request.improver_id, **snapshot,
    })
    state = {"run_id": run_id, "name": request.name, "status": "running",
             "parent_run_ids": [request.parent_run_id] if request.parent_run_id else [],
             "code_pointer": code_pointer, "started_at": True,
             "kind": request.kind, "improver_id": request.improver_id, **snapshot}
    _state_path(repo_root).write_text(json.dumps(state), encoding="utf-8")
    return {"run_id": run_id, "name": request.name, "kind": request.kind, "registered_server_side": registered}


def finish(request: contracts.FinishRun, context) -> dict:
    repo_root = context.root
    path = _state_path(repo_root)
    if not path.exists():
        raise AVError("validation", "No active run — `av run start` first.")
    run_id = json.loads(path.read_text(encoding="utf-8")).get("run_id")
    summary = dict(request.metrics or {})
    endpoint = f"/api/runs/{run_id}/{'fail' if request.failed else 'complete'}"
    client, delivered = None, False
    try:
        client = remote.registry(repo_root)
        if not getattr(client, "locked", False) and client.server_available():
            delivered = remote.send(client, "post", endpoint, json={"metrics_summary": summary}).status_code == 200
    except Exception:
        delivered = False  # the finish still happens here; the registry is told nothing it did not answer for
    # The handoff is written before the run state is removed, because it reads the active run from that file. It never
    # fails the finish.
    handoff_written = False
    try:
        from av_engine.handoff import generate_handoff

        generate_handoff(repo_root, update=True)
        handoff_written = True
    except Exception:
        handoff_written = False
    actions_published = _publish_actions(repo_root, client, run_id)
    path.unlink(missing_ok=True)
    return {"run_id": run_id, "status": "failed" if request.failed else "completed",
            "action_log_object": actions_published, "metrics_summary": summary,
            "delivered_to_registry": delivered, "handoff_written": handoff_written}


def metrics_from_args(raw: tuple) -> dict:
    """`key=value` options of `--metric` as a metrics dictionary."""
    return parse_metric_args(raw)


def listing(request: contracts.ListRuns, context) -> dict:
    cfg = load_config(context.root)
    client = remote.registry(context.root)
    params = {"project_id": request.project_id or cfg.get("project_id"), "limit": request.limit}
    if request.status:
        params["status"] = request.status
    if request.kind:
        params["kind"] = request.kind
    try:
        resp = remote.send(client, "get", "/api/runs", params=params)
        rows = resp.json().get("runs", []) if resp.status_code == 200 else []
    except Exception:
        rows = []
    return {"runs": rows}


def show(request: contracts.OneRun, context) -> dict:
    client = remote.registry(context.root)
    try:
        resp = remote.send(client, "get", f"/api/runs/{request.run_id}")
        body = resp.json()
    except Exception:
        raise AVError("validation", "Registry unreachable or run unknown.") from None
    if resp.status_code != 200 or not isinstance(body, dict) or "id" not in body:
        raise AVError("validation", f"Run {request.run_id} not found on the registry (HTTP {resp.status_code}).")
    return body


def _metrics_of(client, run_id: str) -> dict:
    answer = remote.call(client, "get", f"/api/runs/{run_id}", failed=f"Unknown run: {run_id}")
    return answer.get("metrics_summary") or {}


def integrity_check(request: contracts.CheckIntegrity, context) -> dict:
    """Signals of metric gaming: a large gap between training and evaluation. Reported to the registry, never a gate."""
    client = remote.registry(context.root)
    if not client.server_available():
        raise AVError("unreachable_queued", "Registry unreachable — cannot compare against eval results.")
    train_metrics = _metrics_of(client, request.run_id)
    found = remote.look(client, "/api/eval/results", params={"suite_id": request.suite_id, "run_id": request.run_id})
    rows = (found or {}).get("eval_results", [])
    revealed = [r for r in rows if r.get("revealed") and isinstance(r.get("score"), dict)]
    eval_metrics = revealed[0]["score"] if revealed else {}
    gaps, flagged = {}, []
    for metric, train_value in train_metrics.items():
        eval_value = eval_metrics.get(metric)
        if not isinstance(train_value, (int, float)) or not isinstance(eval_value, (int, float)):
            continue
        gap = abs(train_value - eval_value) / (abs(train_value) if train_value else 1.0)
        gaps[metric] = {"train": train_value, "eval": eval_value, "relative_gap": gap}
        if gap > _GAP_THRESHOLD:
            flagged.append(metric)
    signals = {
        "suite_id": request.suite_id, "has_eval_result": bool(revealed), "metric_gaps": gaps, "flagged_metrics": flagged,
        # both stay unknown rather than guessed: the first needs a training series, the second the suite's data hashes
        "eval_only_improvement": False, "data_overlap": None,
    }
    resp = remote.send(client, "post", f"/api/runs/{request.run_id}/integrity-signals", json={"signals": signals})
    return {**signals, "reported": resp.status_code == 200}


def stop(request: contracts.StopRun, context) -> dict:
    """Something outside the run ends it (a scheduler, an auto-stop check), unlike `finish --fail`."""
    client = remote.registry(context.root)
    if not client.server_available():
        raise AVError("unreachable_queued", "Registry unreachable — cannot stop a remote run.")
    return remote.call(client, "post", f"/api/runs/{request.run_id}/stop", json={"reason": request.reason},
                       failed=f"Could not stop run {request.run_id}")


def parse_rule(rule: str) -> dict:
    """"metric op threshold", e.g. "val_loss < 0.5"."""
    from av_engine.policies import OPERATORS

    parts = rule.split()
    if len(parts) != 3 or parts[1] not in OPERATORS:
        raise AVError("validation", f"Malformed rule {rule!r} — expected \"METRIC OP THRESHOLD\", "
                                    f"OP one of {sorted(OPERATORS)}.")
    metric, op, threshold = parts
    return {"metric": metric, "op": op, "threshold": float(threshold)}


def load_branch_policy(repo_root) -> dict:
    return read_json(_branch_policy_path(repo_root), {})


def set_branch_policy(request: contracts.SetBranchPolicy, context) -> dict:
    """Advisory rules: they recommend branching, merging or abandoning and never do it."""
    given = {"branch_if": request.branch_if, "merge_if": request.merge_if, "abandon_if": request.abandon_if}
    if not any(given.values()):
        raise AVError("validation", "Provide at least one of --branch-if/--merge-if/--abandon-if.")
    policy = {name: parse_rule(rule) for name, rule in given.items() if rule}
    atomic_write_text(_branch_policy_path(context.root), json.dumps(policy, indent=2, sort_keys=True))
    return policy


def show_branch_policy(request: contracts.Nothing, context) -> dict:
    return load_branch_policy(context.root)


def check_branch_policy(request: contracts.OneRun, context) -> dict:
    from av_engine.policies import OPERATORS

    policy = load_branch_policy(context.root)
    if not policy:
        raise AVError("validation", "No branch policy armed — `av run branch-policy set` first.")
    client = remote.registry(context.root)
    if not client.server_available():
        raise AVError("unreachable_queued", "Registry unreachable — cannot read the run's metrics.")
    metrics = _metrics_of(client, request.run_id)
    matched = []
    for action in ("abandon_if", "merge_if", "branch_if"):  # most consequential first
        rule = policy.get(action)
        if not rule:
            continue
        value = metrics.get(rule["metric"])
        if value is not None and OPERATORS[rule["op"]](value, rule["threshold"]):
            matched.append(action.replace("_if", ""))
    return {"run_id": request.run_id, "recommendation": matched[0] if matched else "continue",
            "matched_rules": matched, "metrics": metrics}


def stop_reason(values: list, minimize: bool, patience: int, divergence_factor: float) -> str | None:
    """Why a run with this metric history should stop: "nan", "divergence", "plateau" or None."""
    numeric = [v for v in values if isinstance(v, (int, float))]
    if any(isinstance(v, float) and math.isnan(v) for v in values):
        return "nan"
    if not numeric:
        return None
    best = min(numeric) if minimize else max(numeric)
    latest = numeric[-1]
    # Worse than the best by more than the factor times the best's own size; 1.0 when the best is near zero, so a loss
    # that bottomed out there does not make every later value a divergence.
    scale = max(abs(best), 1.0)
    if (latest > best + divergence_factor * scale) if minimize else (latest < best - divergence_factor * scale):
        return "divergence"
    tail = numeric[-patience:]
    if len(tail) >= patience:
        before = numeric[:-patience] or [tail[0]]
        reference = min(before) if minimize else max(before)
        if not any((v < reference) if minimize else (v > reference) for v in tail):
            return "plateau"
    return None


def auto_stop_check(request: contracts.AutoStopCheck, context) -> dict:
    """One look at the run's committed metric history, for a loop outside to repeat."""
    client = remote.registry(context.root)
    if not client.server_available():
        raise AVError("unreachable_queued", "Registry unreachable — cannot read metric history.")
    points, cursor = [], None
    while True:
        params = {"limit": 200, **({"cursor": cursor} if cursor else {})}
        body = remote.call(client, "get", f"/api/runs/{request.run_id}/metrics", params=params,
                           failed=f"Unknown run: {request.run_id}")
        points.extend(body.get("points", []))
        cursor = body.get("next_cursor")
        if not cursor or not body.get("points"):
            break
    values = [p["metrics"].get(request.metric) for p in points if request.metric in (p.get("metrics") or {})]
    reason = stop_reason(values, request.minimize, request.patience, request.divergence_factor)
    stopped = False
    if reason and request.stop:
        answer = remote.send(client, "post", f"/api/runs/{request.run_id}/stop", json={"reason": reason})
        stopped = answer.status_code == 200
    return {"run_id": request.run_id, "metric": request.metric, "points_seen": len(values), "triggered": reason,
            "stopped": stopped}


def current_run_id(repo_root) -> str | None:
    """The active run id, if any."""
    return resolve_run_id(repo_root)
