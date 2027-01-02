"""av canary — capability canaries (v1.3.1): a small, fixed set of metric-threshold checks
that must not regress, evaluated against HEAD's metrics using the same comparison
primitives `cmd_policy.py`'s model-gate policies use. Suites are content-addressed
(`casobj.py`); `.av/canaries.json` maps a human name to its suite's CAS object id.
"""
import click

from av_core.errors import EXIT_VALIDATION

from av_cli import frame, output
from av_cli.core import current_output_mode, emit_json, ensure_repo

from .. import area, contracts
from ..service.canary import latest_canary_passed, load_registry, registry_path  # noqa: F401 - the names of 1.16


def _run(operation, request):
    return frame.run(operation, request, repo=ensure_repo)


@click.group()
def canary() -> None:
    """Capability canaries: fixed checks that must not regress before an improver promotes."""


@canary.command("register")
@click.argument("name")
@click.argument("file", type=click.Path(exists=True, dir_okay=False))
def canary_register(name: str, file: str) -> None:
    """Register NAME as a canary suite loaded from FILE (JSON: {"checks": [...]})."""
    data = _run(area.REGISTER_CANARY, contracts.RegisterCanary(name, file))
    if output.finish("canary register", data):
        return
    click.secho(f"Canary suite '{name}' registered ({data['checks']} checks).", fg="green")


@canary.command("list")
def canary_list() -> None:
    """List locally registered canary suites."""
    data = _run(area.LIST_CANARIES, contracts.Nothing())
    if output.finish("canary list", data):
        return
    if not data["suites"]:
        click.secho("No canary suites registered — `av canary register NAME FILE`.", fg="yellow")
        return
    for name, oid in sorted(data["suites"].items()):
        click.echo(f"  {name}: {oid[:12]}")


@canary.command("run")
@click.argument("name")
@click.option("--improver", "improver_id", default=None,
              help="Improver version this canary run is FOR (defaults to the current pointer).")
def canary_run(name: str, improver_id: str | None) -> None:
    """Evaluate NAME's checks against HEAD's metrics and report the result to the registry."""
    data = _run(area.RUN_CANARY, contracts.RunCanary(name, improver_id))
    # A failed canary exits 15 in both output modes: passed:false alone must not look like success.
    if current_output_mode() == "json":
        emit_json(None, "canary run", data=data)
        if not data["passed"]:
            ctx_exit(EXIT_VALIDATION)
        return
    click.secho(f"Canary '{name}': {'PASS' if data['passed'] else 'FAIL'}", fg="green" if data["passed"] else "red",
                bold=True)
    for r in data["checks"]:
        click.echo(f"  [{'ok' if r['passed'] else 'FAIL'}] {r['name']}: "
                  f"{r['value']} {r['op']} {r['threshold']}")
    if not data["passed"]:
        ctx_exit(EXIT_VALIDATION)


@canary.command("status")
@click.option("--improver", "improver_id", default=None,
              help="Defaults to the current improver pointer.")
@click.option("--project", "project_id", default=None)
def canary_status(improver_id: str | None, project_id: str | None) -> None:
    """Show the most recent canary result for an improver version."""
    found = _run(area.CANARY_STATUS, contracts.CanaryStatus(improver_id, project_id))
    latest = found["latest"]
    if output.finish("canary status", {"latest": latest}):
        return
    if not latest:
        click.secho(f"No canary results recorded for improver {found['improver_id'][:8]}.", fg="yellow")
        return
    click.secho(f"{'PASS' if latest['passed'] else 'FAIL'} — {latest.get('created_at', '')}",
               fg="green" if latest["passed"] else "red", bold=True)


def ctx_exit(code):
    raise SystemExit(code)
