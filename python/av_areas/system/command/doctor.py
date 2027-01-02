"""av doctor — what is wrong with this repository and this installation, and what can be repaired."""
import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts

_STYLES = {"ok": ("[OK]   ", "green"), "warn": ("[WARN] ", "yellow"), "fixed": ("[FIXED]", "cyan"),
           "would_fix": ("[WOULD FIX]", "cyan")}


def _summary(data: dict) -> tuple[str, str]:
    suffix = " (dry run — nothing was changed)" if data["dry_run"] else ""
    fixed, warnings = data["fixed_count"], data["warning_count"]
    if fixed:
        verb = "would be fixed" if data["dry_run"] else "fixed"
        left = f"{warnings} warning(s) remain" if warnings else "0 warnings remain"
        return f"{fixed} issue(s) {verb}, {left}, 0 errors.{suffix}", "cyan"
    if warnings:
        return f"{warnings} warning(s), 0 errors.{suffix}", "yellow"
    return f"Everything looks good.{suffix}", "green"


def _speed_table(probes: list[dict]) -> None:
    click.echo("")
    click.secho("=== Speed diagnostics (this repo) ===", bold=True, fg="cyan")
    click.echo(f"{'Probe':<42} {'Time':>10}")
    click.echo("-" * 53)
    for probe in probes:
        click.echo(f"{probe['label']:<42} {probe['elapsed_ms']:>8.1f} ms")


@click.command()
@click.option("--fix", is_flag=True, default=False,
              help="Repair fixable issues: re-link pointers, clear tmp leftovers, clear/retry pending-push entries.")
@click.option("--dry-run", "dry_run", is_flag=True, default=False,
              help="With --fix, preview what would be repaired without changing anything.")
@click.option("--speed", "speed", is_flag=True, default=False,
              help="Also print a read-only timing snapshot of this repo's hot paths (index load, config load, file scan, storage stats).")
@click.option("--resources", "resources", is_flag=True, default=False,
              help="Also report memory: this process' and the daemon's RSS, free RAM, the effective "
                   "staging worker count, and which low-memory knobs to set on this machine.")
def doctor(fix: bool, dry_run: bool, speed: bool, resources: bool) -> None:
    """Diagnose common repo and environment problems. Read-only by default; pass --fix to
    repair what's safely recoverable, or --fix --dry-run to preview."""
    from av_cli import __version__

    def report(level: str, message: str) -> None:
        if output.machine_readable():
            return
        label, colour = _STYLES[level]
        click.secho(f"{label} {message}", fg=colour)

    ensure_repo()
    if not output.machine_readable():
        click.secho("Aether-Vault Doctor", bold=True)
        click.secho("-------------------", bold=True)
    data = frame.run(area.DOCTOR, contracts.Doctor(__version__, fix, dry_run, speed, resources),
                     command="doctor", repo=ensure_repo, report=report)
    if output.finish("doctor", data):
        return
    if data["speed_probes"] is not None:
        _speed_table(data["speed_probes"])
    if data["resources"] is not None:
        from ..service.resources import render_resources_report

        render_resources_report(data["resources"], click.echo)
    click.echo("")
    text, colour = _summary(data)
    click.secho(text, fg=colour, bold=True)
