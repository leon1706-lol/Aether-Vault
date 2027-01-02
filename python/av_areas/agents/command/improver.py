"""av improver: versioned improver artifacts, self-edit proposals and the improver's own promotion gate. The gate's
rules are in `.av/improver_policy.json`, apart from the model gate of `av policy`."""
import json
from pathlib import Path

import click

from av_cli import frame, output
from av_cli.core import ensure_repo, fail
from av_core.errors import EXIT_POLICY_DENIED, EXIT_REVIEW_REQUIRED

from .. import area, contracts
from ..service.improver import set_current  # noqa: F401
from ..service.promotion import load_improver_policies, save_improver_policies  # noqa: F401 - the names of 1.16

_RISK_LEVELS = ("low", "medium", "high")


def _run(operation, request):
    return frame.run(operation, request, repo=ensure_repo)


@click.group()
def improver() -> None:
    """Versioned improver artifacts (agent code/prompts/tools/policy) + self-edit lifecycle."""


@improver.command("register")
@click.option("--code", "code_paths", multiple=True, help="Agent code file to include (repeatable).")
@click.option("--prompt", "prompt_paths", multiple=True, help="Prompt file to include (repeatable).")
@click.option("--tool-schema", "tool_schema_paths", multiple=True,
              help="Tool-schema file to include (repeatable).")
@click.option("--parent", "parent_id", default=None,
              help="Parent improver version id (defaults to the current pointer, if any).")
@click.option("--policy-pack", "policy_pack_id", default=None,
              help="Policy pack id this improver version pins (see `av policy pack`).")
@click.option("--sign/--no-sign", default=True, show_default=True,
              help="Sign the manifest with this repo's ed25519 key if one exists "
                   "(`av registry keygen`) — never fails registration if no key is present.")
def improver_register(code_paths, prompt_paths, tool_schema_paths, parent_id, policy_pack_id, sign):
    """Register a new improver version from the given code/prompt/tool-schema files."""
    done = _run(area.REGISTER_IMPROVER, contracts.Register(code_paths, prompt_paths, tool_schema_paths, parent_id,
                                                           policy_pack_id, sign))
    if output.finish("improver register", done):
        return
    click.secho(f"Improver version {done['id']} registered "
                f"({done['code_files']} code, {done['prompt_files']} prompt, "
                f"{done['tool_schema_files']} tool-schema files)"
                + (", signed" if done["signed"] else ""), fg="green")


@improver.command("init")
@click.pass_context
def improver_init(ctx):
    """Register the FIRST improver version (no parent, no files) — a baseline root to
    build lineage from. Shorthand for `av improver register` with nothing else set."""
    ctx.invoke(improver_register, code_paths=(), prompt_paths=(), tool_schema_paths=(),
               parent_id=None, policy_pack_id=None, sign=True)


@improver.command("current")
def improver_current():
    """Show the locally active improver version id, if any."""
    found = _run(area.CURRENT_IMPROVER, contracts.Nothing())
    if output.finish("improver current", found):
        return
    click.echo(found["id"] or "(none — run `av improver init` or `av improver use ID`)")


@improver.command("use")
@click.argument("improver_id")
def improver_use(improver_id: str):
    """Set the locally active improver version pointer (does not validate against the
    registry — use `av improver show ID` first if you want to confirm it exists)."""
    done = _run(area.USE_IMPROVER, contracts.OneImprover(improver_id))
    if output.finish("improver use", done):
        return
    click.secho(f"Active improver version set to {improver_id}", fg="green")


@improver.command("list")
@click.option("--project", "project_id", default=None, help="Defaults to this repo's project.")
@click.option("--limit", default=20, show_default=True)
def improver_list(project_id: str | None, limit: int):
    """List improver versions known to the registry."""
    found = _run(area.LIST_IMPROVERS, contracts.ListImprovers(project_id, limit))
    if output.finish("improver list", found):
        return
    rows = found["improvers"]
    if not rows:
        click.secho("No improver versions registered yet.", fg="yellow")
        return
    current = _run(area.CURRENT_IMPROVER, contracts.Nothing())["id"]
    for r in rows:
        marker = "*" if r["id"] == current else " "
        click.echo(f" {marker}{r['id'][:8]}  parent={((r.get('parent_id') or '-')[:8])}  "
                   f"{r.get('created_at', '')}")


@improver.command("show")
@click.argument("improver_id")
def improver_show(improver_id: str):
    """Show one improver version's manifest content."""
    row = _run(area.SHOW_IMPROVER, contracts.OneImprover(improver_id))
    if output.finish("improver show", row):
        return
    manifest = row["manifest"]
    click.secho(f"Improver {row['id']}", bold=True)
    click.echo(f"  parent: {row.get('parent_id') or '-'}")
    click.echo(f"  created_by: {row.get('created_by') or '-'} at {row.get('created_at')}")
    if manifest:
        click.echo(f"  code files: {len(manifest.get('code', []))}")
        click.echo(f"  prompt files: {len(manifest.get('prompts', []))}")
        click.echo(f"  tool-schema files: {len(manifest.get('tool_schemas', []))}")
        click.echo(f"  signed: {'signature' in manifest}")


@improver.command("lineage")
@click.argument("improver_id")
@click.option("--depth", default=50, show_default=True)
def improver_lineage(improver_id: str, depth: int):
    """Walk one improver version's parent chain."""
    body = _run(area.IMPROVER_LINEAGE, contracts.Lineage(improver_id, depth))
    if output.finish("improver lineage", body):
        return
    for node in body.get("lineage", []):
        click.echo(f"  {node['id'][:8]}  {node.get('created_at', '')}")


@improver.command("propose")
@click.option("--diff", "diff_file", required=True, type=click.Path(exists=True, dir_okay=False),
              help="The proposed change, as a unified diff (or any text — stored verbatim).")
@click.option("--rationale", required=True, help="Why this change is being proposed.")
@click.option("--risk", type=click.Choice(_RISK_LEVELS), default="low", show_default=True,
              help="Predicted risk of applying this change.")
@click.option("--improver", "improver_id", default=None,
              help="Which improver version this proposes to change (defaults to current).")
def improver_propose(diff_file: str, rationale: str, risk: str, improver_id: str | None):
    """Submit a structured self-edit proposal: diff + rationale + predicted risk."""
    ensure_repo()
    diff_text = Path(diff_file).read_text(encoding="utf-8")
    done = _run(area.PROPOSE_CHANGE, contracts.Propose(diff_text, rationale, risk, improver_id))
    if output.finish("improver propose", done):
        return
    click.secho(f"Change set {done['id']} proposed against improver "
                f"{(done['improver_id'] or '(none)')[:8]} (risk: {risk}).", fg="green")


@improver.command("review")
@click.argument("change_set_id")
@click.option("--approve", "decision", flag_value="approved", help="Approve the proposal.")
@click.option("--reject", "decision", flag_value="rejected", help="Reject the proposal.")
def improver_review(change_set_id: str, decision: str | None):
    """Approve or reject a proposed change set (required before `av improver apply`)."""
    if not decision:
        fail(None, "validation", "Pass exactly one of --approve or --reject.")
    result = _run(area.REVIEW_CHANGE, contracts.ReviewChangeSet(change_set_id, decision))
    if output.finish("improver review", result):
        return
    click.secho(f"Change set {change_set_id} -> {decision}", fg="green" if decision == "approved" else "yellow")


@improver.command("apply")
@click.argument("change_set_id")
def improver_apply(change_set_id: str):
    """Apply an APPROVED change set: mints the next improver version (parented on the
    change set's improver_id) and marks the change set 'applied'. This only records the
    version transition and its audit trail -- mechanical diff execution is `av sandbox run`,
    invoked separately before calling this."""
    done = _run(area.APPLY_CHANGE, contracts.OneChangeSet(change_set_id))
    if output.finish("improver apply", done):
        return
    click.secho(f"Change set {change_set_id} applied -> improver {done['new_improver_id']}", fg="green")


@improver.group("policy")
def improver_policy_group() -> None:
    """Improver-gate rules for `av improver promote` (sibling of `av policy`, which
    gates the MODEL — see module docstring for why these are separate files)."""


@improver_policy_group.command("set")
@click.argument("branch")
@click.option("--require-canaries/--no-require-canaries", default=None,
              help="Deny promotion without a passing canary result for the candidate.")
@click.option("--require-signature/--no-require-signature", default=None,
              help="Deny promotion of an unsigned improver manifest.")
@click.option("--require-review/--no-require-review", default=None,
              help="Deny promotion without an approving review on file for the "
                   "candidate (todo.md H.34) — exits 19, not 16, when this is the "
                   "deciding rule. Also blocks on any unresolved/un-waived critique.")
def improver_policy_set(branch: str, require_canaries: bool | None, require_signature: bool | None,
                        require_review: bool | None) -> None:
    """Arm (or adjust) the improver-promotion gate for BRANCH."""
    done = _run(area.SET_GATE, contracts.SetGate(branch, require_canaries, require_signature, require_review))
    if output.finish("improver policy set", done):
        return
    click.secho(f"Improver policy armed for '{branch}': {done['policy']}", fg="green")


@improver_policy_group.command("list")
def improver_policy_list() -> None:
    found = _run(area.LIST_GATES, contracts.Nothing())
    if output.finish("improver policy list", found):
        return
    if not found["policies"]:
        click.secho("No improver policies armed.", fg="yellow")
        return
    for branch, policy in sorted(found["policies"].items()):
        click.echo(f"  {branch}: {json.dumps(policy)}")


@improver_policy_group.command("remove")
@click.argument("branch")
def improver_policy_remove(branch: str) -> None:
    if _run(area.REMOVE_GATE, contracts.OneGate(branch))["removed"]:
        click.secho(f"Improver policy removed for '{branch}'.", fg="green")
    else:
        click.secho(f"No improver policy for '{branch}'.", fg="yellow")


@improver.command("promote")
@click.argument("candidate", required=False, default=None)
@click.option("--into", "into_branch", default="main", show_default=True)
@click.option("--force", is_flag=True, default=False, help="Bypass the armed improver policy explicitly.")
@click.option("--dry-run", "dry_run", is_flag=True, default=False,
              help="Evaluate the decision without landing anything — exits 0 for both "
                   "decisions (a script branches on data.decision, not the exit code), "
                   "same contract as `av promote --dry-run`.")
def improver_promote(candidate: str | None, into_branch: str, force: bool, dry_run: bool) -> None:
    """Dual-gate promotion for the IMPROVER (not the model — see plain `av promote`):
    evaluates `.av/improver_policy.json`'s rules for INTO_BRANCH (require_canaries,
    require_signature, require_review) against CANDIDATE (defaults to the current pointer)."""
    done = _run(area.PROMOTE_IMPROVER, contracts.Promote(candidate, into_branch, force, dry_run))
    if dry_run:
        if output.finish("improver promote", done):
            return
        click.secho(f"[DRY RUN] {done['decision'].upper()}: {done['reason']}",
                    fg="green" if done["decision"] == "allow" else "red")
        return
    if not done["allowed"]:
        if not output.finish("improver promote", done):
            click.secho(f"DENIED: {done['reason']}", fg="red", err=True)
        # require_review denies with 19, not 16: "get it reviewed" is another remedy than a failed check
        raise SystemExit(EXIT_REVIEW_REQUIRED if done["rule"] == "require_review" else EXIT_POLICY_DENIED)
    if output.finish("improver promote", done):
        return
    click.secho(f"Improver {done['candidate']} promoted into '{into_branch}': {done['reason']}", fg="green")


@improver.command("rollback")
@click.option("--to", "target_id", default=None,
              help="Roll back to this improver version id (defaults to `.av/improver/last_good`).")
def improver_rollback(target_id: str | None):
    """One-command rollback to the last known-good improver version."""
    done = _run(area.ROLLBACK_IMPROVER, contracts.Rollback(target_id))
    if output.finish("improver rollback", done):
        return
    click.secho(f"Rolled back — active improver version is now {done['active_improver_id']}", fg="green")
