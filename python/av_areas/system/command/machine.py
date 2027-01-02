"""av hardware — what this machine can do. See docs/getting-started/new-machine.md."""
import click

from av_cli import frame, output

from .. import area, contracts


@click.group()
def hardware() -> None:
    """What this machine can do, and the performance profile that suits it."""


@hardware.command("show")
def hardware_show() -> None:
    """CPU, RAM, GPU, torch, Docker and SHA-256 backend, with hints for any gap."""
    data = frame.run(area.SHOW_HARDWARE, contracts.Nothing(), command="hardware show")
    if output.finish("hardware show", data):
        return
    from av_engine import machine

    click.echo(machine.render_hardware(data))


@hardware.command("verify")
@click.option("--quick", is_flag=True, help="Smaller buffers and matrices.")
@click.option("--cpu-only", is_flag=True, help="Skip the CUDA checks.")
@click.option("--save", is_flag=True, help="Write the result to ~/.aether-vault/hardware/<host>-verify.json.")
def hardware_verify(quick, cpu_only, save) -> None:
    """The arrival proof: SHA backends agree, CUDA works, a GPU matmul matches the CPU's."""
    data = frame.run(area.VERIFY_HARDWARE, contracts.VerifyHardware(quick, cpu_only, save), command="hardware verify")
    if output.finish("hardware verify", data):
        return
    for check in data["checks"]:
        color = {"ok": "green", "skip": "yellow"}.get(check["status"], "red")
        click.secho(f"  {check['status']:<5} {check['name']:<20} {check['detail']}", fg=color)
    if data["report"]:
        click.echo(f"saved to {data['report']}")


@hardware.command("profile")
@click.option("--set", "name", default=None, type=click.Choice(["default", "lowmem", "workstation"]),
              help="Make this the profile for every av command on this machine.")
def hardware_profile(name) -> None:
    """Show the active performance profile and its values, or switch it with --set."""
    data = frame.run(area.HARDWARE_PROFILE, contracts.Profile(name), command="hardware profile")
    if output.finish("hardware profile", data):
        return
    click.echo(f"profile: {data['active']}  ({data['config']})" + ("  [saved]" if name else ""))
    for key, value in data["values"].items():
        click.echo(f"  {key:<20}{value}")
    if not data["values"]:
        click.echo("  (no overrides: every knob keeps its built-in default)")
