"""`av repro`: options in, printing out. The work is in `service/repro.py`."""
import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts
# Code written for 1.16 imports these from here.
from ..service.repro import ReproError, check_run  # noqa: F401


@click.group()
def repro() -> None:
    """Reproducibility: capture numerics settings, then check a run reproduces."""


@repro.command("capture")
@click.option("--run", "run_id", default=None, help="Run id to file this under (default: the active run, else 'current').")
@click.option("--cmd", "command", default=None, help="The command that reproduces the run; `repro check` re-runs it.")
@click.option("--outputs", "outputs", multiple=True, help="Glob of output files `repro check` should compare (repeatable).")
def repro_capture(run_id: str | None, command: str | None, outputs: tuple) -> None:
    """Record RNG state, numerics switches and env vars (full RNG capture: `from av_sdk import repro`)."""
    request = contracts.CaptureRepro(run_id=run_id, command=command, outputs=outputs)
    data = frame.run(area.CAPTURE_REPRO, request, ensure_repo())
    if output.finish("repro capture", data):
        return
    click.secho(f"Captured numerics state for {data['run_id']} -> {data['path']}", fg="green")


@repro.command("check")
@click.argument("run_id")
@click.option("--cmd", "command", default=None, help="Command to re-run (default: the one recorded by `repro capture --cmd`, or the sweep trial's).")
@click.option("--rtol", type=float, default=1e-6, show_default=True)
@click.option("--atol", type=float, default=0.0, show_default=True)
@click.option("--metrics", "metrics_csv", default=None, help="Only compare these metrics (comma-separated).")
@click.option("--outputs", "outputs", multiple=True, help="Glob of output files to compare (default: the recorded ones).")
@click.option("--timeout", type=int, default=3600, show_default=True)
def repro_check(run_id: str, command: str | None, rtol: float, atol: float, metrics_csv: str | None,
                outputs: tuple, timeout: int) -> None:
    """Re-run a run's command and compare metrics and output files against the original within tolerance."""
    request = contracts.CheckRepro(run_id=run_id, command=command, rtol=rtol, atol=atol, metrics=metrics_csv,
                                   outputs=outputs, timeout=timeout)
    data = frame.run(area.CHECK_REPRO, request, ensure_repo())
    if output.finish("repro check", data):
        return
    click.secho(f"Run {run_id} reproduces ({len(data['metrics'])} metric(s), {len(data['outputs'])} output file(s)).", fg="green")
