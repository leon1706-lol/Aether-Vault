"""Install, modules, on and off, settings, hardware, capabilities and `av driver doctor`."""
import subprocess
import sys

import click

from av_cli import driver_frame as host
from av_cli.core import current_output_mode, fail
from av_engine.repo import find_repo_root

from .group import _status_lines, driver


@driver.command("status")
def driver_status() -> None:
    """Show whether AV Driver is installed, active or switched off. Starts nothing."""
    if not host.driver_installed():
        data = {"phase": "not_installed", "state": "not installed", "installed": False, "install": host.PIP_COMMAND}
        host.show(data, "driver status", ["AV Driver: not installed", f"Install it with: {host.PIP_COMMAND}"])
        return
    data = {**host.require_driver().status(), "installed": True}
    host.show(data, "driver status", _status_lines(data))


@driver.command("install")
@click.option("--filesystem", is_flag=True, help="Also install the operating system's filesystem driver (asks first; needs administrator rights).")
@click.option("--yes", is_flag=True, help="Do not ask for confirmation.")
def driver_install(filesystem: bool, yes: bool) -> None:
    """Install AV Driver. It stays inactive until you run 'av driver enable'."""
    if not host.driver_installed():
        command = [sys.executable, "-m", "pip", "install", "aether-vault-driver>=1,<2"]
        if current_output_mode() != "json":
            click.echo("Installing aether-vault-driver ...")
        result = subprocess.run(command, check=False)
        if result.returncode != 0:
            fail(None, "driver_required", f"pip could not install AV Driver (exit {result.returncode}). Try: {host.PIP_COMMAND}")
    api = host.require_driver()
    data = api.install()
    if filesystem:
        data["filesystem_help"] = _filesystem_help(yes)
    host.show(data, "driver install", _status_lines(data) + ([data["filesystem_help"]] if filesystem else []))


def _filesystem_help(yes: bool) -> str:
    """The step that installs the operating system's filesystem driver. It needs administrator rights, so it is explained and
    asked for, never done silently. Only Windows' winget is run for the user; elsewhere the exact command is shown."""
    if sys.platform == "win32":
        step = ["winget", "install", "dokan-dev.Dokany"]
        why = "Dokany lets Windows show a version as a folder. Installing it shows a Windows administrator prompt and may need a restart."
    elif sys.platform == "darwin":
        step = ["brew", "install", "--cask", "macfuse"]
        why = "macFUSE (or FUSE-T) lets macOS show a version as a folder. It needs an administrator and a security approval."
    else:
        step = ["sudo", "apt", "install", "fuse3"]
        why = "fuse3 lets Linux show a version as a folder."
    text = " ".join(step)
    if sys.platform != "win32" or current_output_mode() == "json":
        return f"{why} Run this yourself: {text}"
    if not yes:
        click.echo(why)
        if not click.confirm(f"Run: {text}?", default=False):
            return f"Not installed. Run it yourself when ready: {text}"
    result = subprocess.run(step, check=False)
    return "Installed." if result.returncode == 0 else f"The installer stopped (exit {result.returncode}). Run it yourself: {text}"


@driver.command("uninstall")
@click.option("--purge-cache", is_flag=True, help="Also delete the disk cache.")
@click.option("--yes", is_flag=True, help="Do not ask for confirmation.")
def driver_uninstall(purge_cache: bool, yes: bool) -> None:
    """Remove AV Driver's settings and state. Your repositories are never touched."""
    api = host.require_driver()
    if not yes and current_output_mode() != "json" and not click.confirm("Remove AV Driver's settings" + (" and its cache" if purge_cache else "") + "?", default=False):
        raise click.Abort()
    data = host.guard(lambda: api.uninstall(purge_cache=purge_cache))
    host.show(data, "driver uninstall", ["AV Driver settings are removed" + (" and the cache is deleted" if purge_cache else "; the cache is kept") + ". The package stays; remove it with: pip uninstall aether-vault-driver"])


@driver.command("enable")
@click.argument("modules", nargs=-1)
def driver_enable(modules: tuple) -> None:
    """Enable AV Driver, or only the named modules. Without names: core io security cache data."""
    data = host.guard(lambda: host.require_driver().enable(list(modules) or None))
    host.show(data, "driver enable", _status_lines(data))


@driver.command("disable")
@click.argument("modules", nargs=-1)
def driver_disable(modules: tuple) -> None:
    """Disable the named modules, or all of AV Driver without names."""
    data = host.guard(lambda: host.require_driver().disable(list(modules) or None))
    host.show(data, "driver disable", _status_lines(data))


@driver.command("modules")
def driver_modules() -> None:
    """List the modules and whether each is enabled."""
    rows = host.require_driver().modules()
    host.show({"modules": rows}, "driver modules",
          [f"{'on ' if r['enabled'] else 'off'}  {r['name']:<10} {r['title']}" + (" (required)" if r["required"] else "") for r in rows])


@driver.command("off")
@click.option("--free-cache", is_flag=True, help="Also free the disk cache.")
def driver_off(free_cache: bool) -> None:
    """Switch AV Driver off completely: nothing runs, nothing uses memory, until 'av driver on'."""
    api = host.require_driver()
    data = host.guard(api.switch_off)
    lines = ["AV Driver is off. It uses no memory and starts nothing until you run: av driver on"]
    if free_cache:
        freed = host.guard(api.cache_clear)
        data = {**data, "freed_bytes": freed["freed_bytes"]}
        lines.append(f"Freed {freed['freed_bytes']} bytes of disk cache.")
    host.show(data, "driver off", lines)


@driver.command("on")
def driver_on() -> None:
    """Switch AV Driver on again; the earlier modules and settings come back."""
    data = host.guard(host.require_driver().switch_on)
    host.show(data, "driver on", _status_lines(data))


@driver.command("start")
def driver_start() -> None:
    """Start the runtime now. It also starts by itself when something needs it, and ends when nothing does."""
    data = host.guard(host.require_driver().start)
    host.show(data, "driver start", [f"AV Driver runtime is running (pid {data['pid']}). It ends by itself when nothing is mounted."])


@driver.command("stop")
def driver_stop() -> None:
    """End the runtime. Nothing in the repository or the cache changes."""
    data = host.guard(host.require_driver().stop)
    host.show(data, "driver stop", ["AV Driver runtime stopped." if data["was_running"] else "AV Driver runtime was not running."])


@driver.command("restart")
def driver_restart() -> None:
    """Stop the runtime and start it again."""
    data = host.guard(host.require_driver().restart)
    host.show(data, "driver restart", [f"AV Driver runtime restarted (pid {data['pid']})."])


@driver.command("logs")
@click.option("--lines", default=50, show_default=True, help="How many of the last lines to show.")
def driver_logs(lines: int) -> None:
    """Show the end of the runtime's log."""
    rows = host.require_driver().logs(lines)
    host.show({"lines": rows}, "driver logs", rows or ["The log is empty."])


@driver.command("configure")
@click.option("--profile", type=click.Choice(["minimal", "balanced", "performance", "custom"]), default=None)
@click.option("--set", "sets", multiple=True, metavar="KEY=VALUE", help="A limit or setting, for example disk_cache_gb=50.")
@click.option("--start-at-login/--no-start-at-login", "at_login", default=None,
              help="Start the Driver when you log in (your own account only). Off by default.")
@click.option("--yes", is_flag=True, help="Confirm a setting that lowers safety checks.")
def driver_configure(profile, sets, at_login, yes: bool) -> None:
    """Choose a profile or set single limits. Without options, shows the current values."""
    api = host.require_driver()
    pairs = {}
    for item in sets:
        key, sep, value = item.partition("=")
        if not sep:
            fail(None, "validation", f"--set needs KEY=VALUE, got '{item}'")
        pairs[key.strip()] = value.strip()
    if at_login is not None:
        pairs["start_at_login"] = "true" if at_login else "false"
    if pairs.get("verify.limit") == "tuned" and not yes:
        if current_output_mode() == "json" or not click.confirm(
                "'tuned' lets tuning lower repeat checks of already cached data. Every byte is still checked when it first arrives, "
                "and cached data is re-checked at least every 7 days. Continue?", default=False):
            fail(None, "validation", "verify.limit=tuned needs confirmation: run it without --output json, or add --yes")
    data = host.guard(lambda: api.configure(profile=profile, sets=pairs)) if (profile or pairs) else api.status()
    lines = [f"Profile: {data['profile']}"] + [f"  {k} = {v}" for k, v in data["limits"].items()] + [f"  {k} = {v}" for k, v in data["settings"].items()]
    host.show(data, "driver configure", lines)


@driver.command("hardware")
@click.option("--tune", is_flag=True, help="Measure this machine (under a minute) and keep the fastest correct choices.")
@click.option("--show-choices", is_flag=True, help="Say in plain words what was chosen for each job and why.")
def driver_hardware(tune: bool, show_choices: bool) -> None:
    """Show this machine's processor, memory and graphics card, and what AV Driver uses them for."""
    data = host.guard(lambda: host.require_driver().hardware(tune=tune))
    cpu, gpu = data["cpu"] or {}, data["gpu"]
    topology, workers = data["topology"], data["workers"]
    lines = [f"Processor: {cpu.get('name', 'unknown')} ({cpu.get('physical', '?')} cores, {cpu.get('logical', '?')} threads)",
             f"Memory: {data['ram_gb']} GB",
             "Graphics card: " + (f"{gpu['name']} ({gpu['vram_gb']} GB, driver {gpu['driver']})" if gpu else "none found"),
             f"Workers: {workers['hash']} checksum, {workers['decode']} decompression, {workers['disk']} disk",
             f"Disk of the cache: {data['disk']}. Direct storage to the graphics card: {data['direct_storage']}."]
    if data["pcie"]:
        lines.append("Graphics card connection: " + ", ".join(data["pcie"]) + ".")
    for kind, label in (("cuda", "NVIDIA"), ("hip", "AMD")):
        card = data["cards"][kind]
        if card["available"]:
            names = ", ".join(d["name"] for d in card["devices"])
            lines.append(f"{label}: loading {'and kernels work' if card['kernels'] else 'works; ' + card['reason']} on {names}")
    if len(topology["groups"]) > 1:
        lines.append(f"{len(topology['groups'])} groups of cores with their own cache ({', '.join(f'{m} MB' for m in topology['cache_mb'])}).")
    if not data["tuned"]:
        lines.append("Not tuned yet. Measure this machine with: av driver hardware --tune")
    elif show_choices or tune:
        lines.extend(f"{c['title']}: {c['reason']}" for c in data["choices"].values())
    host.show(data, "driver hardware", lines)


@driver.command("learn")
@click.argument("action", type=click.Choice(["status", "on", "off", "clear"]), default="status")
def driver_learn(action: str) -> None:
    """Fetch ahead what a workload read last time. Off unless you switch it on; what is learned stays on this PC."""
    data = host.guard(lambda: host.require_driver().learning(action))
    lines = [f"Learned loading is {'on' if data['on'] else 'off'}: {data['workloads']} workloads, {data['parts']} parts remembered."]
    if data.get("off_reason"):
        lines.append(f"It switched itself off: {data['off_reason']}.")
    host.show(data, "driver learn", lines)


@driver.command("capabilities")
def driver_capabilities() -> None:
    """What AV Driver can do here, by layer: the Driver, the edition, this repository and its remote."""
    from av_engine import editions

    from av_areas.system.service.capabilities import remote_driver_block, remote_layer, repository_layer

    api = host.require_driver()
    repo_root = find_repo_root()
    repository = repository_layer(repo_root)
    remote = None
    layer = remote_layer(repo_root)
    if layer is not None and layer["status"] == "reachable":
        remote = remote_driver_block(layer["url"])
    data = api.capabilities(editions.current(), None if repository is None else repository["compatible"], remote)
    lines = [f"{row['name']:<16} {('none', 'fallback', 'full')[row['effective']]:<9} {row['note']}" for row in data["capabilities"]]
    host.show(data, "driver capabilities", lines)


@driver.command("doctor")
@click.option("--fix", is_flag=True, help="Clear what is safe to clear: a stale runtime endpoint and old partial downloads.")
def driver_doctor(fix: bool) -> None:
    """Check this machine in seven areas (repository, remote, permissions, cache, filesystem adapter, versions, storage
    format) and say what to do about each problem."""
    from av_engine.fsutil import get_version

    from av_areas.system.service.capabilities import remote_driver_block, remote_layer, repository_layer

    api = host.require_driver()
    repo_root = find_repo_root()
    remote = remote_layer(repo_root)
    context = {"repository": repository_layer(repo_root), "remote": remote, "lite_version": get_version()}
    if remote is not None and remote["status"] == "reachable":
        context["remote"] = {**remote, "driver": remote_driver_block(remote["url"])}
    data = host.guard(lambda: api.doctor(context, fix=fix))
    lines = []
    for kind in data["classes"]:
        rows = [c for c in data["checks"] if c["class"] == kind]
        lines.append(f"{kind}:")
        lines += [f"  {'ok  ' if c['ok'] else 'FAIL'} {c['name']}: {c['detail']}" + (f"  -> {c['fix']}" if c["fix"] and not c["ok"] else "") for c in rows]
    lines += [f"fixed: {item}" for item in data["fixed"]]
    host.show(data, "driver doctor", lines)
