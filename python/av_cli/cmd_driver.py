"""av driver — the optional AV Driver: install, enable modules, switch it off, configure, diagnose.

All click definitions live here so that help, docs and the CLI manifest are the same with or without the Driver
installed; the logic is imported lazily from `av_driver`."""
import importlib.util
import subprocess
import sys

from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from .core import current_output_mode, emit_json, fail

PIP_COMMAND = 'pip install "aether-vault-lite[driver]"'


def driver_installed() -> bool:
    return importlib.util.find_spec("av_driver") is not None


def require_driver():
    """The `av_driver.api` module, or exit 28 with the command that installs it."""
    if not driver_installed():
        fail(None, "driver_required", f"AV Driver is not installed.\n\nInstall it with:\n\n{PIP_COMMAND}\n(or: pip install aether-vault, which includes it)")
    from av_driver import api

    return api


def _driver_error(error) -> None:
    """Map a Driver failure onto the published exit codes."""
    fail(None, error.code, str(error))


def _guard(call):
    from av_sdk.storage import StorageError

    try:
        return call()
    except StorageError as error:
        _driver_error(error)


def _show(data, command: str, lines) -> None:
    if current_output_mode() == "json":
        emit_json(None, command, data=data)
    else:
        for line in lines:
            click.echo(line)


def _status_lines(data: dict) -> list[str]:
    lines = [f"AV Driver {data['version']}: {data['state']}"]
    if data["modules"]:
        lines.append("Modules: " + ", ".join(data["modules"]))
    lines.append(f"Profile: {data['profile']}")
    if data.get("running"):
        lines.append(f"The runtime is running (pid {data['pid']}).")
    if data["off"]:
        lines.append("It is switched off and uses no memory. Switch it on with: av driver on")
    elif data["phase"] == "inactive":
        lines.append("Installed but not enabled. Enable it with: av driver enable")
    return lines


@click.group()
def driver() -> None:
    """Optional AV Driver: open any version as a folder, with a shared verified cache. Off until you enable it."""


@driver.command("status")
def driver_status() -> None:
    """Show whether AV Driver is installed, active or switched off. Starts nothing."""
    if not driver_installed():
        data = {"phase": "not_installed", "state": "not installed", "installed": False, "install": PIP_COMMAND}
        _show(data, "driver status", ["AV Driver: not installed", f"Install it with: {PIP_COMMAND}"])
        return
    data = {**require_driver().status(), "installed": True}
    _show(data, "driver status", _status_lines(data))


@driver.command("install")
@click.option("--filesystem", is_flag=True, help="Also install the operating system's filesystem driver (asks first; needs administrator rights).")
@click.option("--yes", is_flag=True, help="Do not ask for confirmation.")
def driver_install(filesystem: bool, yes: bool) -> None:
    """Install AV Driver. It stays inactive until you run 'av driver enable'."""
    if not driver_installed():
        command = [sys.executable, "-m", "pip", "install", "aether-vault-driver>=1,<2"]
        if current_output_mode() != "json":
            click.echo("Installing aether-vault-driver ...")
        result = subprocess.run(command, check=False)
        if result.returncode != 0:
            fail(None, "driver_required", f"pip could not install AV Driver (exit {result.returncode}). Try: {PIP_COMMAND}")
    api = require_driver()
    data = api.install()
    if filesystem:
        data["filesystem_help"] = _filesystem_help(yes)
    _show(data, "driver install", _status_lines(data) + ([data["filesystem_help"]] if filesystem else []))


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
    api = require_driver()
    if not yes and current_output_mode() != "json" and not click.confirm("Remove AV Driver's settings" + (" and its cache" if purge_cache else "") + "?", default=False):
        raise click.Abort()
    data = _guard(lambda: api.uninstall(purge_cache=purge_cache))
    _show(data, "driver uninstall", ["AV Driver is uninstalled (settings removed" + (", cache deleted" if purge_cache else ", cache kept") + ")."])


@driver.command("enable")
@click.argument("modules", nargs=-1)
def driver_enable(modules: tuple) -> None:
    """Enable AV Driver, or only the named modules. Without names: core io security cache data."""
    data = _guard(lambda: require_driver().enable(list(modules) or None))
    _show(data, "driver enable", _status_lines(data))


@driver.command("disable")
@click.argument("modules", nargs=-1)
def driver_disable(modules: tuple) -> None:
    """Disable the named modules, or all of AV Driver without names."""
    data = _guard(lambda: require_driver().disable(list(modules) or None))
    _show(data, "driver disable", _status_lines(data))


@driver.command("modules")
def driver_modules() -> None:
    """List the modules and whether each is enabled."""
    rows = require_driver().modules()
    _show({"modules": rows}, "driver modules",
          [f"{'on ' if r['enabled'] else 'off'}  {r['name']:<10} {r['title']}" + (" (required)" if r["required"] else "") for r in rows])


@driver.command("off")
@click.option("--free-cache", is_flag=True, help="Also free the disk cache.")
def driver_off(free_cache: bool) -> None:
    """Switch AV Driver off completely: nothing runs, nothing uses memory, until 'av driver on'."""
    api = require_driver()
    data = _guard(api.switch_off)
    _show(data, "driver off", ["AV Driver is off. It uses no memory and starts nothing until you run: av driver on"])


@driver.command("on")
def driver_on() -> None:
    """Switch AV Driver on again; the earlier modules and settings come back."""
    data = _guard(require_driver().switch_on)
    _show(data, "driver on", _status_lines(data))


@driver.command("start")
def driver_start() -> None:
    """Start the runtime now. It also starts by itself when something needs it, and ends when nothing does."""
    data = _guard(require_driver().start)
    _show(data, "driver start", [f"AV Driver runtime is running (pid {data['pid']}). It ends by itself when nothing is mounted."])


@driver.command("stop")
def driver_stop() -> None:
    """End the runtime. Nothing in the repository or the cache changes."""
    data = _guard(require_driver().stop)
    _show(data, "driver stop", ["AV Driver runtime stopped." if data["was_running"] else "AV Driver runtime was not running."])


@driver.command("restart")
def driver_restart() -> None:
    """Stop the runtime and start it again."""
    data = _guard(require_driver().restart)
    _show(data, "driver restart", [f"AV Driver runtime restarted (pid {data['pid']})."])


@driver.command("logs")
@click.option("--lines", default=50, show_default=True, help="How many of the last lines to show.")
def driver_logs(lines: int) -> None:
    """Show the end of the runtime's log."""
    rows = require_driver().logs(lines)
    _show({"lines": rows}, "driver logs", rows or ["The log is empty."])


@driver.command("configure")
@click.option("--profile", type=click.Choice(["minimal", "balanced", "performance", "custom"]), default=None)
@click.option("--set", "sets", multiple=True, metavar="KEY=VALUE", help="A limit or setting, for example disk_cache_gb=50.")
@click.option("--yes", is_flag=True, help="Confirm a setting that lowers safety checks.")
def driver_configure(profile, sets, yes: bool) -> None:
    """Choose a profile or set single limits. Without options, shows the current values."""
    api = require_driver()
    pairs = {}
    for item in sets:
        key, sep, value = item.partition("=")
        if not sep:
            fail(None, "validation", f"--set needs KEY=VALUE, got '{item}'")
        pairs[key.strip()] = value.strip()
    if pairs.get("verify.limit") == "tuned" and not yes:
        if current_output_mode() == "json" or not click.confirm(
                "'tuned' lets tuning lower repeat checks of already cached data. Every byte is still checked when it first arrives, "
                "and cached data is re-checked at least every 7 days. Continue?", default=False):
            fail(None, "validation", "verify.limit=tuned needs confirmation: run it without --output json, or add --yes")
    data = _guard(lambda: api.configure(profile=profile, sets=pairs)) if (profile or pairs) else api.status()
    lines = [f"Profile: {data['profile']}"] + [f"  {k} = {v}" for k, v in data["limits"].items()] + [f"  {k} = {v}" for k, v in data["settings"].items()]
    _show(data, "driver configure", lines)


@driver.command("capabilities")
def driver_capabilities() -> None:
    """What AV Driver can do here, by layer: the Driver, the edition, this repository and its remote."""
    from . import editions
    from .cmd_capabilities import remote_layer, repository_layer

    api = require_driver()
    repo_root = find_repo_root()
    repository = repository_layer(repo_root)
    remote = None
    layer = remote_layer(repo_root)
    if layer is not None and layer["status"] == "reachable":
        remote = _remote_driver_block(layer["url"])
    data = api.capabilities(editions.current(), None if repository is None else repository["compatible"], remote)
    lines = [f"{row['name']:<16} {('none', 'fallback', 'full')[row['effective']]:<9} {row['note']}" for row in data["capabilities"]]
    _show(data, "driver capabilities", lines)


def _remote_driver_block(url: str) -> dict:
    """The `driver` block of the registry's /api/health; empty for a registry that does not publish one."""
    import requests

    try:
        response = requests.get(f"{url.rstrip('/')}/api/health", timeout=3)
        block = response.json().get("driver")
    except (requests.RequestException, ValueError, AttributeError):
        return {}
    return block if isinstance(block, dict) else {}


@driver.command("doctor")
@click.option("--fix", is_flag=True, help="Clear what is safe to clear: a stale runtime endpoint and old partial downloads.")
def driver_doctor(fix: bool) -> None:
    """Check this machine in seven areas (repository, remote, permissions, cache, filesystem adapter, versions, storage
    format) and say what to do about each problem."""
    from .cmd_capabilities import remote_layer, repository_layer
    from .fsutil import get_version

    api = require_driver()
    repo_root = find_repo_root()
    remote = remote_layer(repo_root)
    context = {"repository": repository_layer(repo_root), "remote": remote, "lite_version": get_version()}
    if remote is not None and remote["status"] == "reachable":
        context["remote"] = {**remote, "driver": _remote_driver_block(remote["url"])}
    data = _guard(lambda: api.doctor(context, fix=fix))
    lines = []
    for kind in data["classes"]:
        rows = [c for c in data["checks"] if c["class"] == kind]
        lines.append(f"{kind}:")
        lines += [f"  {'ok  ' if c['ok'] else 'FAIL'} {c['name']}: {c['detail']}" + (f"  -> {c['fix']}" if c["fix"] else "") for c in rows]
    lines += [f"fixed: {item}" for item in data["fixed"]]
    _show(data, "driver doctor", lines)
