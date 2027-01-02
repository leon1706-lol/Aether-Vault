"""Branch protection: the armed rules in `.av/policies.json` and the decision whether a commit may land. Enforcement is
the client's; a signature is tamper evidence, not a PKI."""
from __future__ import annotations

from av_core.errors import AVError
from av_engine import remote
from av_engine.callsite import repository
from av_engine.commitpath import resolve_run_id
from av_engine.policies import load_policies, save_policies

from .. import contracts, rules


def resolve_ref_ancestor(repo_root, ref_name: str | None) -> str | None:
    """REF or REF~N (such as `main~1`) as a commit hash; `~N` walks N first parents back from REF."""
    from av_engine.handoff import _commit_parent, load_commit, resolve_head
    from av_engine.refs import RevisionError, resolve_rev

    if ref_name and ref_name != "HEAD":
        try:
            return resolve_rev(repo_root, ref_name)
        except RevisionError as exc:
            if exc.reason == "ambiguous_revision":
                raise

    base_name, sep, hops_raw = (ref_name or "").partition("~")
    hops = 0
    if sep:
        try:
            hops = int(hops_raw)
        except ValueError:
            base_name = ref_name  # not a real ~N suffix: take it literally
            hops = 0

    if base_name in (None, "", "HEAD"):
        cur = resolve_head(repo_root)[1]
    else:
        p = repo_root / ".av" / "refs" / "heads" / base_name
        cur = p.read_text().strip() if p.exists() else base_name  # else: a raw commit hash

    seen = set()
    for _ in range(hops):
        if not cur or cur in seen:
            return None
        seen.add(cur)
        cur = _commit_parent(load_commit(repo_root, cur))
    return cur


def latest_metrics_for_ref(repo_root, ref_name: str | None) -> dict | None:
    """The metrics of the first commit that has any, walking back from the ref."""
    from av_engine.handoff import _commit_parent, load_commit

    cur = resolve_ref_ancestor(repo_root, ref_name)
    seen = set()
    while cur and cur not in seen:
        seen.add(cur)
        c = load_commit(repo_root, cur)
        if not c:
            break
        m = c.get("metrics") or {}
        if isinstance(m, dict) and m:
            return m
        cur = _commit_parent(c)
    return None


def candidate_is_signed(repo_root, candidate_ref) -> tuple[bool, str]:
    """The candidate's own embedded signature (not a detached one), and why it does not count."""
    from av_core.signing import SigningUnavailable, verify_signature
    from av_engine.handoff import load_commit

    commit = load_commit(repo_root, candidate_ref) if candidate_ref else None
    if not commit:
        return False, "candidate commit not found"
    if not isinstance(commit.get("signature"), dict):
        return False, "candidate commit is unsigned"
    try:
        ok, reason = verify_signature(commit)
    except SigningUnavailable as exc:
        return False, str(exc)
    return ok, reason


def report_outcome(repo_root, decision: str, rule: str | None) -> None:
    """A note on the active run about the decision. Never raises; silent without a run or a registry."""
    try:
        run_id = resolve_run_id(repo_root)
        if not run_id:
            return
        remote.registry(repo_root).report_run_policy_outcome(run_id, decision, rule)
    except Exception:
        pass  # telemetry only: a failed report must never change the promotion


def set_policy(request: contracts.SetPolicy, context) -> dict:
    root, branch = repository(context), request.branch
    pol = load_policies(root)
    if (request.metric is None) != (request.op is None):
        raise AVError("validation", "METRIC and OP must be given together (or both omitted for a signature-only policy).")
    entry: dict = {}
    if request.metric is not None:
        entry["metric"] = request.metric
        entry["op"] = request.op
        if request.baseline_ref:
            entry["baseline_ref"] = request.baseline_ref
        if request.threshold is not None:
            entry["threshold"] = request.threshold
        if "baseline_ref" not in entry and "threshold" not in entry:
            raise AVError("validation", "Provide --baseline-ref or --threshold.")
    elif request.baseline_ref or request.threshold is not None:
        raise AVError("validation", "--baseline-ref/--threshold require METRIC and OP.")
    if request.require_signature:
        entry["require_signature"] = True
    if request.protect_tag:
        if not branch.startswith("tag:"):
            raise AVError("validation", "--protect-tag needs a 'tag:<glob>' target, e.g. 'tag:release/*'.")
        entry["protect_tag"] = True
    if not entry:
        raise AVError("validation", "Provide METRIC OP (with --baseline-ref/--threshold), --require-signature and/or "
                                    "--protect-tag.")
    pol[branch] = entry
    save_policies(root, pol)
    return {"branch": branch, "policy": entry}


def listing(request: contracts.Nothing, context) -> dict:
    return {"policies": load_policies(repository(context))}


def remove(request: contracts.OnePolicy, context) -> dict:
    root = repository(context)
    pol = load_policies(root)
    removed = pol.pop(request.branch, None) is not None
    if removed:
        save_policies(root, pol)
    return {"branch": request.branch, "removed": removed}


def enforce(repo_root, target_branch: str, candidate_metrics: dict | None, baseline_metrics_fn,
            candidate_ref=None, *, report=report_outcome, signed=candidate_is_signed) -> None:
    """Raise `policy_denied` when TARGET_BRANCH is protected and the candidate does not pass. `candidate_ref` is the
    commit being merged, for `require_signature`."""
    pol = load_policies(repo_root).get(target_branch)
    if not pol:
        return
    if pol.get("require_signature"):
        ok, sig_reason = signed(repo_root, candidate_ref)
        if not ok:
            report(repo_root, "deny", "require_signature")
            raise AVError("policy_denied",
                          f"promotion to '{target_branch}' denied: require_signature is armed and "
                          f"the candidate is not validly signed ({sig_reason}). "
                          "Sign it (`av registry keygen` then re-commit) or override consciously "
                          "with --force.")
    # a policy without a "metric" is a signature-only gate, not an incomplete metric rule
    if not pol.get("metric"):
        report(repo_root, "allow", "require_signature" if pol.get("require_signature") else None)
        return
    base_ref = pol.get("baseline_ref")
    baseline = baseline_metrics_fn(base_ref) if base_ref else None
    ok, reason = rules.evaluate(pol, candidate_metrics, baseline)
    report(repo_root, "allow" if ok else "deny", f"metric:{pol['metric']}{pol.get('op', '')}")
    if not ok:
        raise AVError("policy_denied", f"promotion to '{target_branch}' denied: {reason}. "
                                       "Override consciously with --force.")


def decide(request: contracts.DecidePromotion, context) -> dict:
    """Whether the candidate may land on the branch, which rule said so and why. Nothing is changed."""
    from av_engine.handoff import load_commit, resolve_head

    root, into = repository(context), request.into
    entry = load_policies(root).get(into)
    candidate = request.candidate or resolve_head(root)[1]
    commit = load_commit(root, candidate) if candidate else None
    if commit is None:
        raise AVError("validation", f"Unknown candidate: {request.candidate}")

    allowed, reason, rule = True, "no policy armed", None
    if entry and not request.force:
        # the signature first: a refusal then says "unsigned", not a metric message when both fail
        if entry.get("require_signature"):
            signed, sig_reason = candidate_is_signed(root, candidate)
            if not signed:
                allowed, rule = False, "require_signature"
                reason = f"require_signature is armed and the candidate is not validly signed ({sig_reason})"
        if allowed and entry.get("metric"):
            base_ref = entry.get("baseline_ref")
            baseline = latest_metrics_for_ref(root, base_ref) if base_ref else None
            allowed, reason = rules.evaluate(entry, commit.get("metrics"), baseline)
            rule = f"metric:{entry['metric']}{entry.get('op', '')}"
        elif allowed and entry.get("require_signature"):
            reason, rule = "require_signature: candidate is validly signed", "require_signature"
    elif request.force and entry:
        reason, rule = f"policy BYPASSED via --force on '{into}'", "force"
    return {"allowed": allowed, "reason": reason, "rule": rule, "candidate": candidate, "armed": bool(entry)}


def report_decision(request: contracts.ReportDecision, context) -> dict:
    report_outcome(repository(context), request.decision, request.rule)
    return {}
