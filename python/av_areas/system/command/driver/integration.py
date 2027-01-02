"""What plugs into the operating system: Explorer, the kernel module, repair and safe mode."""
import os

import click

from av_cli import driver_frame as host
from av_cli.core import current_output_mode, fail

from .group import driver


@driver.group("explorer")
def driver_explorer() -> None:
    """Entries in the file manager's right-click menu (opt-in, only for you)."""


@driver_explorer.command("install")
def driver_explorer_install() -> None:
    """Add "Mount this version", "Show differences" and "Unmount" to folders, and "Where did this come from?" to files."""
    data = host.guard(lambda: host.require_driver().explorer("install"))
    host.show(data, "driver explorer install", [f"Added {len(data['entries'])} menu entries. On Windows 11 they are under 'Show more options'."])


@driver_explorer.command("remove")
def driver_explorer_remove() -> None:
    """Take the entries away again."""
    data = host.guard(lambda: host.require_driver().explorer("remove"))
    host.show(data, "driver explorer remove", [f"Removed {data['removed']} menu entries."])


@driver_explorer.command("run")
@click.argument("action", type=click.Choice(["mount", "differences", "origin", "unmount"]))
@click.argument("path", type=click.Path(path_type=str))
def driver_explorer_run(action: str, path: str) -> None:
    """What a menu entry runs. It waits for Enter, so that the window can be read."""
    api = host.require_driver()
    target = os.path.abspath(path)
    try:
        if action == "mount":
            view = target.rstrip("\\/") + "-view"
            os.makedirs(view, exist_ok=True)
            data = host.guard(lambda: api.mount(view, repo_root=target, repo=target))
            host.show(data, "driver explorer run", [f"Mounted {target} at {view}"])
        elif action == "origin":
            from ..fs import provenance_lines

            found = host.guard(lambda: api.provenance(target))
            host.show(found, "driver explorer run", provenance_lines(found))
        elif action == "differences":
            changes = host.guard(lambda: api.overlay_diff(target))
            lines = [f"{kind}: {name}" for kind, names in changes.items() for name in names]
            host.show(changes, "driver explorer run", lines or ["Nothing changed."])
        else:
            data = host.guard(lambda: api.unmount(target))
            host.show(data, "driver explorer run", [f"Unmounted {target}"])
    finally:
        if current_output_mode() != "json":
            click.pause("Press any key to close...")


@driver.group("kernel")
def driver_kernel() -> None:
    """The optional Linux module that reads finished files straight from disk (GPL-2.0, packaged apart)."""


@driver_kernel.command("status")
def driver_kernel_status() -> None:
    """Whether the module is installed and loaded. Every mount works without it."""
    data = host.guard(lambda: host.require_driver().kernel_status())
    lines = ([f"Loaded: {'yes' if data['loaded'] else 'no'}", f"Installed with DKMS: {'yes' if data['installed'] else 'no'}"]
             if data["available"] else [])
    host.show(data, "driver kernel status", lines + ([data["note"]] if data["note"] else []))


def _kernel_change(action: str, source: str | None, yes: bool) -> None:
    api = host.require_driver()
    plan = host.guard(lambda: api.kernel_plan(action, source))
    if current_output_mode() != "json":
        click.echo("This adds a small kernel module (GPL-2.0) that only reads finished, verified files. It runs:"
                   if action == "install" else "This unloads and removes the module. It runs:")
        for command in plan["steps"]:
            click.echo("  " + " ".join(command))
    if not yes:
        if current_output_mode() == "json":
            fail(None, "validation", "pass --yes: this changes the running kernel")
        click.confirm("Go on?", abort=True)
    data = host.guard(lambda: api.kernel_run(plan))
    host.show({**data, "steps": plan["steps"]}, f"driver kernel {action}", ["Done." if action == "install" else "Removed."])


@driver_kernel.command("install")
@click.option("--source", default=None, type=click.Path(file_okay=False), help="The aether-vault-kmod folder.")
@click.option("--yes", is_flag=True, help="Do not ask.")
def driver_kernel_install(source, yes) -> None:
    """Build and load the module with DKMS (Linux, needs root)."""
    _kernel_change("install", source, yes)


@driver_kernel.command("remove")
@click.option("--yes", is_flag=True, help="Do not ask.")
def driver_kernel_remove(yes) -> None:
    """Unload and remove the module."""
    _kernel_change("remove", None, yes)


@driver.group("repair")
def driver_repair() -> None:
    """Re-check the cache and mounted repositories and repair what is damaged."""


def _repair(action: str, repo: str | None = None) -> None:
    data = host.guard(lambda: host.require_driver().repair(action, repo))
    report = data.get("report") or {}
    lines = [f"Self-repair is {'on' if data['on'] else 'off'}; {len(data['repositories'])} repositories are watched."]
    if report:
        lines.append(f"Last check: {report['checked']} objects, {len(report['repaired'])} repaired, {len(report['lost'])} could not be saved.")
    for item in report.get("lost", []):
        used = ", ".join(f"{u['path']} ({u['commit'][:7]})" for u in item["used_by"][:5])
        lines.append(f"  lost {item['object'][:12]} in {item['repository']}: {used or 'no commit uses it'}")
    host.show(data, f"driver repair {action}", lines)


@driver_repair.command("status")
def driver_repair_status() -> None:
    """When the last check ran and what it found."""
    _repair("status")


@driver_repair.command("run")
@click.option("--repo", default=None, help="Check this repository only.")
def driver_repair_run(repo: str | None) -> None:
    """Check everything now."""
    _repair("run", repo)


@driver_repair.command("on")
def driver_repair_on() -> None:
    """Check in the background once a week, on mains power, while the PC is idle."""
    _repair("on")


@driver_repair.command("off")
def driver_repair_off() -> None:
    """No background checks."""
    _repair("off")


@driver.group("safe-mode")
def driver_safe_mode() -> None:
    """Safe mode starts after three crashes in ten minutes: mounts are read-only and optional parts stay off."""


def _safe_mode(action: str) -> None:
    data = host.guard(lambda: host.require_driver().safe_mode(action))
    lines = [f"Safe mode is {'ON' if data['safe'] else 'off'}."]
    if data["reason"]:
        lines.append(f"Last crash: {data['reason']} ({data['crashes']} recently). Log: {data['log']}")
    host.show(data, f"driver safe-mode {action}", lines)


@driver_safe_mode.command("status")
def driver_safe_mode_status() -> None:
    """Is safe mode on, and why."""
    _safe_mode("status")


@driver_safe_mode.command("leave")
def driver_safe_mode_leave() -> None:
    """Leave safe mode. Only you can."""
    _safe_mode("leave")
