"""av branch protect / av promote — promotion guardrails for autonomous loops (v1.2.0).
Policies live in .av/policies.json: {"<branch>": {"metric", "op", "baseline_ref",
"require_signature"}} — `metric`/`op` and `require_signature` are independent gates,
either or both may be present. Enforcement is CLIENT-SIDE at merge/push-to-protected-
branch time; signature checking is tamper evidence, not a PKI (no key-to-identity binding).
"""

import contextlib
import io
import json

import click

from av_core.errors import EXIT_VALIDATION, AVError
from av_engine.commitpath import resolve_run_id  # noqa: F401 - the names of 1.16
from av_engine.policies import load_policies, save_policies  # noqa: F401
from av_engine.policies import OPERATORS as _OPS  # noqa: F401

from av_cli import frame, output
from av_cli.cmd_collab import company
from av_cli.core import EXIT_POLICY_DENIED, current_output_mode, emit_json, ensure_repo, fail, json_envelope

from .. import area, contracts
from ..rules import evaluate  # noqa: F401
from ..service import policy as service
from ..service.policy import candidate_is_signed
from ..service.policy import latest_metrics_for_ref as _latest_metrics_for_ref  # noqa: F401
from ..service.policy import report_outcome as _report_policy_outcome
from ..service.policy import resolve_ref_ancestor as _resolve_ref_ancestor  # noqa: F401


def _run(operation, request):
    return frame.run(operation, request, repo=ensure_repo)


@click.group()
def policy() -> None:
    """Branch protection policies evaluated client-side before merges/promotions."""


policy.add_command(company)


@policy.command("set")
@click.argument("branch")
@click.argument("metric", required=False, default=None)
@click.argument("op", type=click.Choice(["<", "<=", ">", ">="]), required=False, default=None)
@click.option("--baseline-ref", default=None, help="Compare against this ref's latest metrics.")
@click.option("--threshold", type=float, default=None, help="Absolute threshold instead of a baseline.")
@click.option("--require-signature", "require_signature", is_flag=True, default=False,
              help="v1.2.5: deny promotion/merge of a candidate with no valid embedded "
                   "signature on this branch. Tamper evidence, not a PKI — this does not "
                   "bind a key to an identity. Combine with METRIC/OP for both gates, or "
                   "pass alone (with no METRIC/OP) for a signature-only policy.")
@click.option("--protect-tag", "protect_tag", is_flag=True, default=False,
              help="V1.9.0: with a `tag:<glob>` BRANCH (e.g. 'tag:release/*'), forbid moving matching "
                   "tags with `av tag --force` (exit 16).")
def policy_set(branch: str, metric: str | None, op: str | None, baseline_ref: str | None,
               threshold: float | None, require_signature: bool, protect_tag: bool):
    """Require METRIC OP baseline/threshold and/or a valid signature before writes land on BRANCH.

    METRIC and OP are optional when --require-signature is used alone (a signature-only
    policy, e.g. `av policy set main --require-signature`)."""
    data = _run(area.SET_POLICY, contracts.SetPolicy(branch, metric, op, baseline_ref, threshold, require_signature,
                                                     protect_tag))
    if output.finish("policy set", data):
        return
    click.secho(f"Policy armed for '{branch}': {data['policy']}", fg="green")


@policy.command("list")
def policy_list():
    data = _run(area.LIST_POLICIES, contracts.Nothing())
    if output.finish("policy list", data):
        return
    if not data["policies"]:
        click.secho("No policies armed.", fg="yellow")
        return
    for br, p in sorted(data["policies"].items()):
        click.echo(f"  {br}: {json.dumps(p)}")


@policy.command("remove")
@click.argument("branch")
def policy_remove(branch: str):
    data = _run(area.REMOVE_POLICY, contracts.OnePolicy(branch))
    if output.finish("policy remove", data):
        return
    if data["removed"]:
        click.secho(f"Policy removed for '{branch}'.", fg="green")
    else:
        click.secho(f"No policy for '{branch}'.", fg="yellow")


def enforce_policy(repo_root, target_branch: str, candidate_metrics: dict | None,
                   baseline_metrics_fn, candidate_ref=None) -> None:
    """Fails the command with `policy_denied` when TARGET_BRANCH is protected and the candidate does not pass."""
    try:
        service.enforce(repo_root, target_branch, candidate_metrics, baseline_metrics_fn, candidate_ref,
                        report=_report_policy_outcome, signed=candidate_is_signed)
    except AVError as exc:
        fail(None, exc.code, exc.message)


@click.command()
@click.argument("candidate", required=False, default=None)
@click.option("--into", "into_branch", default="main", show_default=True)
@click.option("--force", is_flag=True, default=False, help="Bypass the armed policy explicitly.")
@click.option("--dry-run", "dry_run", is_flag=True, default=False,
              help="Evaluate the policy decision and which rule would decide it, "
                   "without landing anything — touches nothing either way.")
@click.pass_context
def promote(ctx, candidate: str | None, into_branch: str, force: bool, dry_run: bool) -> None:
    """Evaluate INTO_BRANCH's armed policy against CANDIDATE's latest metrics, then land it."""
    found = _run(area.DECIDE_PROMOTION, contracts.DecidePromotion(candidate, into_branch, force))
    allowed, reason, deciding_rule, cand_ref = found["allowed"], found["reason"], found["rule"], found["candidate"]
    pol_entry = found["armed"]
    repo_root = ensure_repo()

    if dry_run:
        # Exits 0 for BOTH decisions (a script branches on data.decision, not the exit
        # code) -- dry-run never fails just because the real promotion would have.
        decision = "allow" if allowed else "deny"
        if output.finish("promote", {"dry_run": True, "decision": decision,
                                             "rule": deciding_rule, "reason": reason}):
            return
        color = "green" if allowed else "red"
        click.secho(f"[DRY RUN] {decision.upper()}: {reason}"
                    + (f" (rule: {deciding_rule})" if deciding_rule else ""), fg=color)
        return

    # Freeze blocks the real landing (never a dry run), also with --force: it is the stronger gate.
    from av_cli.cmd_freeze import freeze_guard

    freeze_guard(repo_root)

    # Report the real decision for the active run -- dry runs above are excluded.
    if pol_entry:
        _run(area.REPORT_DECISION, contracts.ReportDecision("allow" if allowed else "deny", deciding_rule))

    if not allowed:
        denial = {"allowed": False, "forced": bool(force and pol_entry), "reason": reason, "rule": deciding_rule}
        if current_output_mode() == "json":
            click.echo(json.dumps(json_envelope("promote", data=denial, error_code="policy_denied", error_message=reason)))
        else:
            click.secho(f"DENIED: {reason}", fg="red", err=True)
        ctx_exit(EXIT_POLICY_DENIED)
    if pol_entry and current_output_mode() != "json":
        click.secho(f"Policy PASS: {reason}", fg="green")

    # Land it: switch to the target branch and merge the candidate (real single path).
    # NOTE: merge's own policy hook is bypassed here ON PURPOSE — after checkout, HEAD is
    # the BASELINE tip, so a merge-side re-check would compare the baseline against
    # itself and falsely deny strict-inequality policies. promote IS the enforcement.
    from av_cli.cmd_history import checkout
    from av_cli.cmd_sync import merge as merge_cmd

    from av_engine.handoff import resolve_head

    if resolve_head(repo_root)[0] != into_branch:
        if current_output_mode() != "json":
            ctx.invoke(checkout, target=into_branch)
        else:
            # checkout emits its own envelope; promote prints exactly one.
            checkout_output = io.StringIO()
            try:
                with contextlib.redirect_stdout(checkout_output):
                    ctx.invoke(checkout, target=into_branch)
            except SystemExit:
                click.echo(checkout_output.getvalue(), nl=False)
                raise

    merge_kwargs = dict(
        target=cand_ref,
        message=f"Promote {str(cand_ref)[:7]} into {into_branch}"
                + (" [policy bypassed]" if force and pol_entry else ""),
        policy_ours=False, policy_theirs=False, no_ff=True,
        force=bool(pol_entry),  # enforcement already happened above
    )

    if current_output_mode() != "json":
        ctx.invoke(merge_cmd, **merge_kwargs)
        return

    # merge_cmd emits its own top-level JSON envelope -- capture its output instead of
    # letting it reach real stdout, and fold the parsed envelope into promote's own single
    # combined one. On a merge failure, forward its captured envelope verbatim and re-raise.
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            ctx.invoke(merge_cmd, **merge_kwargs)
    except SystemExit:
        click.echo(buf.getvalue(), nl=False)
        raise

    merge_line = buf.getvalue().strip().splitlines()[-1] if buf.getvalue().strip() else "{}"
    merge_data = json.loads(merge_line).get("data")
    emit_json(None, "promote", data={"allowed": True, "forced": bool(force and pol_entry),
                                     "reason": reason, "rule": deciding_rule,
                                     "merge": merge_data})


def ctx_exit(code):
    raise SystemExit(code)


# ---------------------------------------------------------------------------
# Signed policy packs — an append-only, hash-chained publication log for promotion-rule
# changes. Separate from `.av/policies.json` (the local, mutable, currently-armed rules);
# a policy pack is a published snapshot with a tamper-evident history.
# ---------------------------------------------------------------------------

_PACK_WHY = "policy packs are server-authoritative."

@click.group("pack")
def policy_pack() -> None:
    """Signed, hash-chained, append-only publication log for promotion-rule changes."""


@policy_pack.command("publish")
@click.argument("file", type=click.Path(exists=True, dir_okay=False))
@click.option("--sign/--no-sign", default=True, show_default=True)
def pack_publish(file: str, sign: bool) -> None:
    """Publish FILE (any JSON document — typically .av/policies.json and/or
    .av/improver_policy.json) as the next entry on this project's policy-pack chain."""
    from av_cli.cmd_freeze import freeze_guard

    freeze_guard(ensure_repo())
    data = _run(area.PUBLISH_PACK, contracts.PublishPack(file, sign))
    if output.finish("policy pack publish", data):
        return
    click.secho(f"Policy pack {data['id']} published (prev: {(data['prev_id'] or '-')[:8]})"
               + (", signed" if data["signed"] else ""), fg="green")


def rollback_policy_pack(repo_root) -> dict:
    """Re-publishes the previous pack's document as the newest chain entry (the chain is append-only, so a rollback is a
    new entry, never a deletion). Guard-free: `av incident rollback` calls it right after freezing."""
    return frame.run(area.ROLLBACK_PACK, contracts.Nothing(), repo_root)


@policy_pack.command("show")
@click.argument("pack_id")
def pack_show(pack_id: str) -> None:
    """Show one policy pack's content and chain metadata."""
    row = _run(area.SHOW_PACK, contracts.OnePack(pack_id))
    if output.finish("policy pack show", row):
        return
    click.secho(f"Policy pack {row['id']}", bold=True)
    click.echo(f"  prev: {row.get('prev_id') or '-'}")
    click.echo(f"  chain_hash: {row.get('chain_hash')}")
    click.echo(f"  published_by: {row.get('published_by') or '-'} at {row.get('created_at')}")
    if row["document"]:
        click.echo(f"  signed: {'signature' in row['document']}")


@policy_pack.command("log")
@click.option("--project", "project_id", default=None, help="Defaults to this repo's project.")
@click.option("--limit", default=20, show_default=True)
def pack_log(project_id: str | None, limit: int) -> None:
    """List this project's policy-pack chain, newest first."""
    found = _run(area.PACK_LOG, contracts.PackLog(project_id, limit))
    if output.finish("policy pack log", found):
        return
    if not found["policy_packs"]:
        click.secho("No policy packs published yet.", fg="yellow")
        return
    for r in found["policy_packs"]:
        click.echo(f"  {r['id'][:8]}  prev={((r.get('prev_id') or '-')[:8])}  {r.get('created_at', '')}")


@policy_pack.command("verify")
@click.argument("pack_id")
def pack_verify(pack_id: str) -> None:
    """Verify one policy pack's chain hash and (if present) its signature."""
    data = _run(area.VERIFY_PACK, contracts.OnePack(pack_id))
    chain_ok = data["chain_ok"]
    if current_output_mode() == "json":
        emit_json(None, "policy pack verify", data=data)
        # A broken chain must not exit 0 just because JSON mode already emitted chain_ok: false.
        if not chain_ok:
            ctx_exit(EXIT_VALIDATION)
        return
    click.secho(f"chain: {'OK' if chain_ok else 'BROKEN'}", fg="green" if chain_ok else "red")
    click.secho(f"signature: {data['reason']}", fg="green" if data["signature_ok"] else "yellow")
    if not chain_ok:
        ctx_exit(EXIT_VALIDATION)


policy.add_command(policy_pack)
