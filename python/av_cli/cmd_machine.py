"""`av hardware` (V1.8.0): what this machine can do. Logic lives in `av_engine.machine` / `perfprofile`; this module only
parses flags and renders. `av migrate` is the integrations area's. See docs/getting-started/new-machine.md."""
import json

import click

from av_areas.integrations.command.migrate import migrate

from .core import fail
from . import output

__all__ = ["hardware", "migrate"]


@click.group()
def hardware() -> None:
    """What this machine can do, and the performance profile that suits it."""


@hardware.command("show")
def hardware_show() -> None:
    """CPU, RAM, GPU, torch, Docker and SHA-256 backend, with hints for any gap."""
    from av_engine import machine

    facts = machine.detect_hardware()
    data = {**facts, "class": machine.hardware_class(facts), "hints": machine.hardware_hints(facts)}
    if output.finish("hardware show", data):
        return
    click.echo(machine.render_hardware(facts))


@hardware.command("verify")
@click.option("--quick", is_flag=True, help="Smaller buffers and matrices.")
@click.option("--cpu-only", is_flag=True, help="Skip the CUDA checks.")
@click.option("--save", is_flag=True, help="Write the result to ~/.aether-vault/hardware/<host>-verify.json.")
def hardware_verify(quick, cpu_only, save) -> None:
    """The arrival proof: SHA backends agree, CUDA works, a GPU matmul matches the CPU's."""
    from av_engine import machine

    checks = machine.verify_hardware(cpu_only=cpu_only, quick=quick)
    failed = [c for c in checks if c["status"] == "fail"]
    report = None
    if save:
        path = machine.hardware_report_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"checks": checks, "ok": not failed}, indent=1), encoding="utf-8", newline="\n")
        report = str(path)
    if failed:
        fail(None, "validation", f"{len(failed)} check(s) failed: " + "; ".join(f"{c['name']}: {c['detail']}" for c in failed),
             data={"checks": checks, "report": report})
    if output.finish("hardware verify", {"checks": checks, "ok": True, "report": report}):
        return
    for check in checks:
        color = {"ok": "green", "skip": "yellow"}.get(check["status"], "red")
        click.secho(f"  {check['status']:<5} {check['name']:<20} {check['detail']}", fg=color)
    if report:
        click.echo(f"saved to {report}")


@hardware.command("profile")
@click.option("--set", "name", default=None, type=click.Choice(["default", "lowmem", "workstation"]),
              help="Make this the profile for every av command on this machine.")
def hardware_profile(name) -> None:
    """Show the active performance profile and its values, or switch it with --set."""
    from av_engine import perfprofile

    path = str(perfprofile._config_path())
    if name:
        path = str(perfprofile.set_profile(name))
    active = perfprofile.active_profile_name()
    data = {"active": active, "values": perfprofile.PROFILES[active], "profiles": list(perfprofile.PROFILE_NAMES),
            "config": path, "set": bool(name)}
    if output.finish("hardware profile", data):
        return
    click.echo(f"profile: {active}  ({path})" + ("  [saved]" if name else ""))
    for key, value in perfprofile.PROFILES[active].items():
        click.echo(f"  {key:<20}{value}")
    if not perfprofile.PROFILES[active]:
        click.echo("  (no overrides: every knob keeps its built-in default)")
