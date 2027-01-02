"""`av sweep`: options in, printing out. The work is in `service/sweep_ops.py` and `service/sweeps.py`."""
import json

import click

from av_cli import frame, output
from av_cli.core import ensure_repo, fail
from av_engine import perfprofile

from .. import area, contracts


@click.group()
def sweep() -> None:
    """Hyper-parameter sweeps: grid or seeded random search over child runs."""


@sweep.command("create")
@click.option("--name", required=True, help="Sweep name (the id gets a short suffix).")
@click.option("--spec", "spec_path", required=True, type=click.Path(exists=True, dir_okay=False),
              help="JSON/YAML spec: params, command template with {param} placeholders, metric, direction.")
@click.option("--grid", "grid", is_flag=True, help="Cartesian grid over list-valued params (the default).")
@click.option("--random", "random_k", type=int, default=None, metavar="K", help="K seeded random samples instead of a grid.")
@click.option("--seed", type=int, default=0, show_default=True)
def sweep_create(name: str, spec_path: str, grid: bool, random_k: int | None, seed: int) -> None:
    """Expand a spec into trials and save the sweep."""
    from ..service.sweeps import SweepError, load_spec

    if grid and random_k is not None:
        fail(None, "validation", "--grid and --random are mutually exclusive")
    repo_root = ensure_repo()
    try:
        spec = load_spec(spec_path)
    except (SweepError, OSError) as error:
        fail(None, "validation", str(error))
    data = frame.run(area.CREATE_SWEEP, contracts.CreateSweep(name=name, spec=spec, random_k=random_k, seed=seed),
                     repo_root)
    if output.finish("sweep create", data):
        return
    click.secho(f"Sweep {data['id']}: {data['trials']} trial(s) ({data['mode']}). "
                f"Run it with `av sweep run {data['id']}`.", fg="green")


@sweep.command("run")
@click.argument("sweep_id")
@click.option("--parallel", type=str, default=None, metavar="N|auto",
              help="Trials at once (default: the active profile's test_workers, 1 unless workstation).")
@click.option("--sandbox", is_flag=True, help="Run each trial through `av sandbox run` (local driver).")
@click.option("--dry-run", is_flag=True, help="Show the expanded commands without running anything.")
@click.option("--timeout", type=int, default=None, help="Per-trial timeout in seconds.")
@click.option("--rerun-failed/--skip-failed", default=True, show_default=True,
              help="Retry failed trials when resuming a sweep.")
def sweep_run(sweep_id: str, parallel: str | None, sandbox: bool, dry_run: bool, timeout: int | None,
              rerun_failed: bool) -> None:
    """Run the pending trials as child runs; resumable after an interruption."""
    repo_root = ensure_repo()
    try:
        workers = perfprofile.test_workers(parallel)
    except ValueError as exc:
        raise click.BadParameter(str(exc), param_hint="--workers")
    request = contracts.RunSweep(sweep_id=sweep_id, parallel=workers, sandbox=sandbox,
                                 dry_run=dry_run, timeout=timeout, only_pending=rerun_failed)
    result = frame.run(area.RUN_SWEEP, request, repo_root)
    if output.finish("sweep run", result):
        return
    if dry_run:
        for trial in result["trials"]:
            click.echo(f"  #{trial['index']}  {' '.join(trial['argv'])}")
        return
    click.secho(f"Sweep {result['sweep']}: {result['completed']} completed, {result['failed']} failed "
                f"({result['status']}).", fg="green" if not result["failed"] else "yellow")
    if result["best"]:
        click.echo(f"  best trial #{result['best']['index']}: {result['best']['params']}")


@sweep.command("list")
def sweep_list() -> None:
    """List this repo's sweeps."""
    data = frame.run(area.LIST_SWEEPS, contracts.Nothing(), ensure_repo())
    if output.finish("sweep list", data):
        return
    rows = data["sweeps"]
    for row in rows:
        click.echo(f"{row['id']:<28} {row['status']:<10} {row['done']}/{row['trials']} done, {row['failed']} failed  "
                   f"[{row['mode']}, {row['metric']}]")
    if not rows:
        click.echo("No sweeps yet — `av sweep create`.")


@sweep.command("show")
@click.argument("sweep_id")
def sweep_show(sweep_id: str) -> None:
    """One sweep with every trial's parameters and metrics."""
    found = frame.run(area.SHOW_SWEEP, contracts.OneSweep(sweep_id), ensure_repo())
    if output.finish("sweep show", found):
        return
    click.secho(f"{found['id']}  [{found['status']}]  {found['mode']}, optimise {found['spec']['metric']} "
                f"({found['spec'].get('direction', 'min')})", bold=True)
    metric = found["spec"]["metric"]
    for trial in found["trials"]:
        value = trial["metrics"].get(metric)
        click.echo(f"  #{trial['index']:<3} {trial['status']:<9} {json.dumps(trial['params'])}"
                   + (f"  {metric}={value}" if value is not None else ""))


@sweep.command("best")
@click.argument("sweep_id")
@click.option("--metric", default=None, help="Defaults to the spec's metric.")
@click.option("--direction", type=click.Choice(["min", "max"]), default=None, help="Defaults to the spec's direction.")
def sweep_best(sweep_id: str, metric: str | None, direction: str | None) -> None:
    """The best completed trial by a metric."""
    data = frame.run(area.BEST_TRIAL, contracts.BestTrial(sweep_id, metric, direction), ensure_repo())
    if output.finish("sweep best", data):
        return
    best = data["trial"]
    click.echo(f"#{best['index']}  {json.dumps(best['params'])}  run {best['run_id']}")
    for key, value in best["metrics"].items():
        click.echo(f"  {key}: {value}")
