"""The gate of the improver (not of the model, which `av promote` guards): rules per branch in
`.av/improver_policy.json`, the registry's own decision on top, and the way back."""
from __future__ import annotations

from av_areas.evaluation.service.canary import latest_canary_passed
from av_core.errors import AVError
from av_core.review_gate import review_decision
from av_engine import casobj, remote
from av_engine.callsite import online, repository
from av_engine.freeze import refuse_if_frozen
from av_engine.fsutil import atomic_write_json, atomic_write_text, read_json
from av_engine.repo import current_improver_id

from .. import contracts
from .improver import improver_dir, set_current
from .shared import WHY_IMPROVER, fetch


def policy_path(repo_root):
    return repo_root / ".av" / "improver_policy.json"


def load_improver_policies(repo_root) -> dict:
    """{branch: {"require_canaries": bool, "require_signature": bool, "require_review": bool}}."""
    return read_json(policy_path(repo_root), {})


def save_improver_policies(repo_root, policies: dict) -> None:
    atomic_write_json(policy_path(repo_root), policies, sort_keys=True)


def set_gate(request: contracts.SetGate, context) -> dict:
    root = repository(context)
    policies = load_improver_policies(root)
    entry = dict(policies.get(request.branch, {}))
    for name in ("require_canaries", "require_signature", "require_review"):
        if getattr(request, name) is not None:
            entry[name] = getattr(request, name)
    if not entry:
        raise AVError("validation", "Provide --require-canaries and/or --require-signature and/or --require-review.")
    policies[request.branch] = entry
    save_improver_policies(root, policies)
    return {"branch": request.branch, "policy": entry}


def gates(request: contracts.Nothing, context) -> dict:
    return {"policies": load_improver_policies(repository(context))}


def remove_gate(request: contracts.OneGate, context) -> dict:
    root = repository(context)
    policies = load_improver_policies(root)
    removed = policies.pop(request.branch, None) is not None
    if removed:
        save_improver_policies(root, policies)
    return {"branch": request.branch, "removed": removed}


def evaluate_gate(repo_root, client, project_id: str, policy: dict, candidate: str) -> tuple[bool, str, str | None]:
    """The armed rules in order: (allowed, reason, deciding rule) of the first refusal, else of the pass."""
    if policy.get("require_canaries") and not latest_canary_passed(repo_root, client, project_id, candidate):
        return False, "require_canaries: no passing canary result found", "require_canaries"
    if policy.get("require_signature"):
        resp = remote.send(client, "get", f"/api/improvers/{candidate}")
        manifest = fetch(repo_root, client, resp.json().get("manifest_object_id")) if resp.status_code == 200 else None
        signed, why = casobj.verify_object(manifest or {})
        if not signed:
            return False, f"require_signature: {why}", "require_signature"
    if policy.get("require_review"):
        target = {"target_type": "improver", "target_id": candidate}
        reviews = (remote.look(client, "/api/reviews", params=target) or {}).get("reviews", [])
        open_critiques = (remote.look(client, "/api/critiques",
                                      params={**target, "status": "open"}) or {}).get("critiques", [])
        passed, why = review_decision([r["decision"] for r in reviews], len(open_critiques))
        if not passed:
            return False, why or "require_review", "require_review"
    return True, "improver policy satisfied", None


def server_decision(repo_root, candidate: str, into_branch: str, force: bool, dry_run: bool) -> dict | None:
    """The registry's decision (its policy pack outranks local files), or None when it cannot be asked: promotion stays
    usable offline. A forced bypass the registry refuses to an unprivileged token is a scope refusal."""
    try:
        client = remote.registry(repo_root)
        if not client.server_available():
            return None
        resp = remote.send(client, "post", f"/api/improvers/{candidate}/promote",
                           json={"into_branch": into_branch, "force": force, "dry_run": dry_run}, timeout=30)
    except Exception:
        return None
    if resp.status_code == 403:
        raise AVError("scope_denied", "The registry refuses --force without the admin scope.")
    return resp.json() if resp.status_code == 200 else None


def promote(request: contracts.Promote, context) -> dict:
    """The decision as data, whether it allows or not; the caller turns a refusal into its own error."""
    root = repository(context)
    candidate = request.candidate or current_improver_id(root)
    if not candidate:
        raise AVError("validation", "No candidate improver: pass one, or `av improver use ID` first.")
    branch = request.into_branch
    policy = load_improver_policies(root).get(branch)
    allowed, reason, rule = True, "no improver policy armed", None
    if policy and not request.force:
        _, cfg, client = online(context, WHY_IMPROVER)
        allowed, reason, rule = evaluate_gate(root, client, cfg["project_id"], policy, candidate)
    elif policy:
        reason, rule = f"improver policy BYPASSED via --force on '{branch}'", "force"
    if allowed:
        # Only a locally allowed promotion is shown to the registry, so a refusal leaves no "allowed" record behind.
        decided = server_decision(root, candidate, branch, request.force, request.dry_run)
        if decided and decided.get("policy_pack_id"):
            allowed, reason, rule = decided["allowed"], decided["reason"], decided["rule"]
    if request.dry_run:
        return {"dry_run": True, "decision": "allow" if allowed else "deny", "rule": rule, "reason": reason}
    refuse_if_frozen(root)
    if not allowed:
        return {"allowed": False, "reason": reason, "rule": rule}
    (improver_dir(root) / "promoted").mkdir(parents=True, exist_ok=True)
    atomic_write_text(improver_dir(root) / "promoted" / branch, candidate)
    return {"allowed": True, "reason": reason, "rule": rule, "into": branch, "candidate": candidate}


def rollback(request: contracts.Rollback, context) -> dict:
    """Back to the last known good version. No freeze check: an incident must always be able to roll back."""
    root = repository(context)
    last_good = improver_dir(root) / "last_good"
    target = request.target_id or (last_good.read_text(encoding="utf-8").strip() if last_good.exists() else None)
    if not target:
        raise AVError("validation", "No rollback target: pass --to ID, or apply a change set first "
                                    "(that's what records `.av/improver/last_good`).")
    set_current(root, target)
    return {"active_improver_id": target}
