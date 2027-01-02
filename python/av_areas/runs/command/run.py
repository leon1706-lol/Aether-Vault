"""`av run`: a run groups the commits of one training effort. Options in, printing out; the work is in
`service/runs.py`."""

import json

import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts
from ..service.runs import current_run_id, metrics_from_args  # noqa: F401 - 1.16 imports current_run_id from here


@click.group()
def run() -> None:
    """Experiment runs: group commits, track lineage and metrics summaries."""


_RUN_KINDS = ("train", "meta", "scoring", "eval")


@run.command()
@click.argument("name", required=False)
@click.option("--parent", "parent_run_id", default=None,
              help="Parent run id (fine-tune descended from that run).")
@click.option("--kind", "kind", type=click.Choice(_RUN_KINDS), default="train", show_default=True,
              help="v1.3.1: 'meta' improves the improver itself (agent code/prompts/"
                   "tools/policy), not the target model — see `av improver`. 'scoring' "
                   "and 'eval' are for the held-out eval vault (`av eval`).")
@click.option("--improver-id", "improver_id", default=None,
              help="v1.3.1: the improver version (see `av improver list`) that authored "
                   "this run, when known.")
def start(name: str | None, parent_run_id: str | None, kind: str, improver_id: str | None) -> None:
    """Start a run; every subsequent commit is filed under it (also via AV_RUN_ID)."""
    request = contracts.StartRun(name=name, parent_run_id=parent_run_id, kind=kind, improver_id=improver_id)
    data = frame.run(area.START, request, ensure_repo())
    if output.finish("run start", data):
        return
    where = "server + local" if data["registered_server_side"] else "LOCAL ONLY (will register on first push)"
    kind_suffix = f" [{kind}]" if kind != "train" else ""
    click.secho(f"Run {data['run_id']}{kind_suffix} started ({where}). Commits now carry run:{data['run_id']}.",
                fg="green")


@run.command()
@click.option("--fail", "as_failed", is_flag=True, default=False, help="Mark as failed.")
@click.option("--metric", "metrics_raw", multiple=True, help="key=value final metric.")
def finish(metrics_raw: tuple, as_failed: bool) -> None:
    """Complete (or fail) the active run and clear local state."""
    repo_root = ensure_repo()
    request = contracts.FinishRun(failed=as_failed, metrics=metrics_from_args(metrics_raw))
    data = frame.run(area.FINISH, request, repo_root)
    if output.finish("run finish", data):
        return
    where = " (registry updated)" if data["delivered_to_registry"] else " (local only)"
    click.secho(f"Run {data['run_id']} → {data['status']}{where}", fg="green" if not as_failed else "yellow")


@run.command("list")
@click.option("--project", "project_id", default=None, help="Defaults to this repo's project.")
@click.option("--status", "status_filter", default=None)
@click.option("--kind", "kind_filter", type=click.Choice(_RUN_KINDS), default=None,
              help="v1.3.1: filter to one run kind (train/meta/scoring/eval).")
@click.option("--limit", default=20, show_default=True)
def list_runs(project_id: str | None, status_filter: str | None, kind_filter: str | None,
              limit: int) -> None:
    """List runs known to the registry."""
    request = contracts.ListRuns(project_id=project_id, status=status_filter, kind=kind_filter, limit=limit)
    data = frame.run(area.LIST, request, ensure_repo())
    if output.finish("run list", data):
        return
    rows = data["runs"]
    if not rows:
        click.secho("No runs on the registry yet.", fg="yellow")
        return
    for r in rows:
        ms = r.get("metrics_summary") or {}
        tail = ", ".join(f"{k}={v}" for k, v in list(ms.items())[:3])
        kind_prefix = f"{r.get('kind', 'train'):>7} " if r.get("kind", "train") != "train" else "        "
        click.echo(f"  [{r['status']:>9}]{kind_prefix}{r['id'][:8]}  {(r.get('name') or '-'):<20} {tail}")


@run.command()
@click.argument("run_id")
def show(run_id: str) -> None:
    """Show one run incl. linked commits."""
    body = frame.run(area.SHOW, contracts.OneRun(run_id), ensure_repo())
    if output.finish("run show", body):
        return
    kind_suffix = f" ({body.get('kind')})" if body.get("kind", "train") != "train" else ""
    click.secho(f"Run {body['id']} [{body['status']}]{kind_suffix} {body.get('name') or ''}", bold=True)
    if body.get("improver_id"):
        click.echo(f"  improver: {body['improver_id'][:12]}")
    cp = body.get("code_pointer") or {}
    if cp.get("git_sha"):
        dirty = "dirty" if cp.get("dirty") else "clean"
        click.echo(f"  code: {cp.get('git_remote')}@{str(cp['git_sha'])[:10]} ({dirty})")
    for k, v in (body.get("metrics_summary") or {}).items():
        click.echo(f"  {k}: {v}")
    hashes = body.get("commit_hashes") or []
    click.echo(f"  commits: {len(hashes)}")


@run.command("integrity-check")
@click.argument("run_id")
@click.option("--suite", "suite_id", required=True, help="Eval suite to compare against (av eval).")
def run_integrity_check(run_id: str, suite_id: str) -> None:
    """Compute metric-gaming detection signals (todo.md B.10) for RUN_ID against SUITE_ID's
    most recent (revealed) score, and report them to the registry — best-effort, never a
    gate. Flags a large relative train/eval gap on any metric present in both."""
    data = frame.run(area.INTEGRITY_CHECK, contracts.CheckIntegrity(run_id, suite_id), ensure_repo())
    if output.finish("run integrity-check", data):
        return
    if data["flagged_metrics"]:
        click.secho(f"⚠ train/eval gap flagged on: {', '.join(data['flagged_metrics'])}", fg="yellow", bold=True)
    else:
        click.secho("No large train/eval gaps detected.", fg="green")
    for metric, g in data["metric_gaps"].items():
        click.echo(f"  {metric}: train={g['train']} eval={g['eval']} (gap {g['relative_gap']:.1%})")


@run.command("stop")
@click.argument("run_id")
@click.option("--reason", default=None,
              help="plateau|divergence|nan|canary_failure|budget, or free text.")
def run_stop(run_id: str, reason: str | None) -> None:
    """External stop (todo.md D.19/D.20) — distinct from `run finish --fail`: this is
    something OUTSIDE the run deciding to end it (a scheduler, an auto-stop check), not
    the training process reporting its own failure."""
    body = frame.run(area.STOP, contracts.StopRun(run_id, reason), ensure_repo())
    if output.finish("run stop", body):
        return
    click.secho(f"Run {run_id} stopped" + (f" ({reason})" if reason else "") + ".", fg="yellow")


@run.group("branch-policy")
def run_branch_policy() -> None:
    """Advisory branch/merge/abandon recommendations based on a run's metrics."""


@run_branch_policy.command("set")
@click.option("--branch-if", default=None, help='e.g. "val_loss < 0.3"')
@click.option("--merge-if", default=None, help='e.g. "val_loss < 0.1"')
@click.option("--abandon-if", default=None, help='e.g. "val_loss > 2.0"')
def branch_policy_set(branch_if: str | None, merge_if: str | None, abandon_if: str | None) -> None:
    request = contracts.SetBranchPolicy(branch_if=branch_if, merge_if=merge_if, abandon_if=abandon_if)
    policy = frame.run(area.SET_BRANCH_POLICY, request, ensure_repo())
    if output.finish("run branch-policy set", policy):
        return
    click.secho(f"Branch policy armed: {policy}", fg="green")


@run_branch_policy.command("show")
def branch_policy_show() -> None:
    policy = frame.run(area.SHOW_BRANCH_POLICY, contracts.Nothing(), ensure_repo())
    if output.finish("run branch-policy show", policy):
        return
    click.echo(json.dumps(policy, indent=2) if policy else "No branch policy armed.")


@run_branch_policy.command("check")
@click.argument("run_id")
def branch_policy_check(run_id: str) -> None:
    data = frame.run(area.CHECK_BRANCH_POLICY, contracts.OneRun(run_id), ensure_repo())
    if output.finish("run branch-policy check", data):
        return
    click.secho(f"Recommendation: {data['recommendation'].upper()}",
                fg="red" if data["recommendation"] == "abandon" else "green")


@run.command("auto-stop-check")
@click.argument("run_id")
@click.option("--metric", "metric_name", required=True, help="Metric to monitor, e.g. val_loss.")
@click.option("--minimize/--maximize", default=True, show_default=True,
              help="Whether improvement means the metric going down (loss) or up (accuracy).")
@click.option("--patience", type=int, default=5, show_default=True,
              help="Consecutive non-improving points before flagging a plateau.")
@click.option("--divergence-factor", type=float, default=3.0, show_default=True,
              help="Flag divergence when the latest value exceeds this multiple of the best seen.")
@click.option("--stop/--no-stop", "do_stop", default=False,
              help="Actually call `av run stop` when a condition triggers (default: report only).")
def run_auto_stop_check(run_id: str, metric_name: str, minimize: bool, patience: int,
                        divergence_factor: float, do_stop: bool) -> None:
    """Plateau/divergence/NaN detection over RUN_ID's committed METRIC history (todo.md
    D.19) — a one-shot check an external loop (`av watch`, a scheduler) re-runs
    periodically; not a daemon itself. Reuses the existing uncapped per-commit metric
    series (`GET /api/runs/{id}/metrics`, v1.3.0) rather than tracking a second copy of
    training history anywhere."""
    request = contracts.AutoStopCheck(run_id=run_id, metric=metric_name, minimize=minimize, patience=patience,
                                      divergence_factor=divergence_factor, stop=do_stop)
    data = frame.run(area.AUTO_STOP_CHECK, request, ensure_repo())
    if output.finish("run auto-stop-check", data):
        return
    if data["triggered"]:
        click.secho(f"⚠ auto-stop condition met: {data['triggered']}" + (" (stopped)" if data["stopped"] else ""),
                    fg="red", bold=True)
    else:
        click.secho("No auto-stop condition met.", fg="green")
