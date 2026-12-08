"""av sweep (V1.8.0): expand a parameter spec into trials, run each as a child run, pick the best.
State is local (`.av/sweeps/<id>.json`), so sweeps work fully offline."""
import json

from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from .core import current_output_mode, emit_json


def _load(repo_root, sweep_id):
    from .sweeps import SweepError, load_sweep

    try:
        return load_sweep(repo_root, sweep_id)
    except SweepError as error:
        fail(None, "validation", str(error))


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
    from .sweeps import SweepError, create_sweep, load_spec

    if grid and random_k is not None:
        fail(None, "validation", "--grid and --random are mutually exclusive")
    repo_root = ensure_repo()
    try:
        created = create_sweep(repo_root, name, load_spec(spec_path), random_k=random_k, seed=seed)
    except (SweepError, OSError) as error:
        fail(None, "validation", str(error))
    data = {"id": created["id"], "name": name, "mode": created["mode"], "trials": len(created["trials"]),
            "seed": seed}
    if current_output_mode() == "json":
        emit_json(None, "sweep create", data=data)
        return
    click.secho(f"Sweep {created['id']}: {len(created['trials'])} trial(s) ({created['mode']}). "
                f"Run it with `av sweep run {created['id']}`.", fg="green")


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
    from .cmd_devtools import resolve_test_workers
    from .sweeps import SweepError, run_sweep

    repo_root = ensure_repo()
    found = _load(repo_root, sweep_id)
    workers = resolve_test_workers(parallel)
    try:
        result = run_sweep(repo_root, found, parallel=workers, use_sandbox=sandbox, dry_run=dry_run,
                           timeout=timeout, only_pending=rerun_failed)
    except SweepError as error:
        fail(None, "validation", str(error))
    if current_output_mode() == "json":
        emit_json(None, "sweep run", data=result)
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
    from .sweeps import list_sweeps

    rows = list_sweeps(ensure_repo())
    if current_output_mode() == "json":
        emit_json(None, "sweep list", data={"sweeps": rows})
        return
    for row in rows or []:
        click.echo(f"{row['id']:<28} {row['status']:<10} {row['done']}/{row['trials']} done, {row['failed']} failed  "
                   f"[{row['mode']}, {row['metric']}]")
    if not rows:
        click.echo("No sweeps yet — `av sweep create`.")


@sweep.command("show")
@click.argument("sweep_id")
def sweep_show(sweep_id: str) -> None:
    """One sweep with every trial's parameters and metrics."""
    found = _load(ensure_repo(), sweep_id)
    if current_output_mode() == "json":
        emit_json(None, "sweep show", data=found)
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
    from .sweeps import best_trial

    found = _load(ensure_repo(), sweep_id)
    best = best_trial(found, metric, direction)
    if best is None:
        fail(None, "validation", f"no completed trial of {found['id']} has a numeric "
                                  f"'{metric or found['spec']['metric']}' metric")
    if current_output_mode() == "json":
        emit_json(None, "sweep best", data={"sweep": found["id"], "metric": metric or found["spec"]["metric"],
                                            "trial": best})
        return
    click.echo(f"#{best['index']}  {json.dumps(best['params'])}  run {best['run_id']}")
    for key, value in best["metrics"].items():
        click.echo(f"  {key}: {value}")
