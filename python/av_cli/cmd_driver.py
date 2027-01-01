"""av driver — the optional AV Driver: install, enable modules, switch it off, configure, diagnose.

All click definitions live here so that help, docs and the CLI manifest are the same with or without the Driver
installed; the logic is imported lazily from `av_driver`."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys

from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from . import admin_http
from .core import EditionGroup, current_output_mode, emit_json, ensure_repo, fail

PIP_COMMAND = 'pip install "aether-vault-lite[driver]"'


def driver_installed() -> bool:
    return importlib.util.find_spec("av_driver") is not None


def forget_cached_rights() -> None:
    """After a sign-out, lock or account removal: AV Driver's cache asks for proof again. Never blocks that command."""
    home = os.environ.get("AV_DRIVER_HOME") or str(Path.home() / ".aether-vault" / "driver")
    if not os.path.isfile(os.path.join(home, "cache", "index.sqlite")) or not driver_installed():
        return
    try:
        from av_driver import api

        api.forget_rights()
    except Exception as exc:  # a broken cache must not keep someone signed in
        click.echo(f"warning: AV Driver's cached rights could not be dropped: {exc}", err=True)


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
    if data.get("core"):
        lines.append(f"Core: {data['core']['running']} ({data['core']['why']})")
    if data.get("running"):
        lines.append(f"The runtime is running (pid {data['pid']}).")
    if data["off"]:
        lines.append("It is switched off and uses no memory. Switch it on with: av driver on")
    elif data["phase"] == "inactive":
        lines.append("Installed but not enabled. Enable it with: av driver enable")
    if data.get("safe_mode", {}).get("safe"):
        lines.append(f"SAFE MODE: {data['safe_mode']['reason']}. Leave it with: av driver safe-mode leave")
    if data.get("verify"):
        lines.append(f"Cached data is re-checked: {data['verify']['level']} (set by {data['verify']['chosen_by']}).")
    for save in data.get("saves", []):
        end = {"committed": f"committed as {save['commit'][:12]}", "failed": f"FAILED: {save['error']}",
               "writing": "not committed yet", "interrupted": "NOT committed: the program ended first"}.get(save["phase"], save["phase"])
        lines.append(f"Save of {save['name']} ('{save['message']}'): {end}")
    return lines


@click.group(cls=EditionGroup)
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
    _show(data, "driver uninstall", ["AV Driver settings are removed" + (" and the cache is deleted" if purge_cache else "; the cache is kept") + ". The package stays; remove it with: pip uninstall aether-vault-driver"])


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
    lines = ["AV Driver is off. It uses no memory and starts nothing until you run: av driver on"]
    if free_cache:
        freed = _guard(api.cache_clear)
        data = {**data, "freed_bytes": freed["freed_bytes"]}
        lines.append(f"Freed {freed['freed_bytes']} bytes of disk cache.")
    _show(data, "driver off", lines)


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
@click.option("--start-at-login/--no-start-at-login", "at_login", default=None,
              help="Start the Driver when you log in (your own account only). Off by default.")
@click.option("--yes", is_flag=True, help="Confirm a setting that lowers safety checks.")
def driver_configure(profile, sets, at_login, yes: bool) -> None:
    """Choose a profile or set single limits. Without options, shows the current values."""
    api = require_driver()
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
    data = _guard(lambda: api.configure(profile=profile, sets=pairs)) if (profile or pairs) else api.status()
    lines = [f"Profile: {data['profile']}"] + [f"  {k} = {v}" for k, v in data["limits"].items()] + [f"  {k} = {v}" for k, v in data["settings"].items()]
    _show(data, "driver configure", lines)


@driver.group("cache")
def driver_cache() -> None:
    """The verified object cache."""


def _size_text(count: int) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if count < 1024 or unit == "TB":
            return f"{count:.0f} {unit}" if unit == "B" else f"{count:.1f} {unit}"
        count /= 1024
    return str(count)  # pragma: no cover - the loop always returns


@driver_cache.command("status")
def cache_status() -> None:
    """Size, entries, pins, grants and damaged entries."""
    data = _guard(lambda: require_driver().cache_stats())
    _show(data, "driver cache status", [f"{data['objects']} objects, {_size_text(data['bytes'])} of {_size_text(data['budget'])}",
                                        f"{data['pins']} pinned, {data['grants']} grants, {data['leases']} open, {data['quarantined']} damaged set aside",
                                        f"{data.get('mount_indexes', 0)} mount indexes",
                                        f"Verification: {data['verify']}"])


@driver_cache.command("stats")
def cache_stats_command() -> None:
    """The same numbers as status, for scripts."""
    data = _guard(lambda: require_driver().cache_stats())
    _show(data, "driver cache stats", [f"{key}: {value}" for key, value in data.items()])


@driver_cache.command("clear")
@click.option("--yes", is_flag=True, help="Do not ask for confirmation.")
def cache_clear_command(yes: bool) -> None:
    """Drop every cached object that is not pinned or in use. Your repositories are not touched."""
    api = require_driver()
    if not yes and current_output_mode() != "json" and not click.confirm("Delete the cached objects?", default=False):
        raise click.Abort()
    data = _guard(api.cache_clear)
    _show(data, "driver cache clear", [f"Dropped {data['dropped']} objects, freed {_size_text(data['freed_bytes'])}."])


@driver_cache.command("verify")
def cache_verify_command() -> None:
    """Re-hash every cached object and set damaged ones aside."""
    data = _guard(lambda: require_driver().cache_verify())
    if data["damaged"]:
        fail(None, "integrity_failed", f"{len(data['damaged'])} of {data['checked']} cached objects were damaged and set aside "
             f"(first: {data['damaged'][0][:12]}); they are fetched again when read")
    _show(data, "driver cache verify", [f"Checked {data['checked']}, damaged 0, missing {len(data['missing'])}."])


@driver_cache.command("pin")
@click.argument("name")
@click.argument("digests", nargs=-1, required=True)
@click.option("--for", "hold", default=None, help="End the pin by itself after this long, for example 2h or 90m.")
def cache_pin_command(name: str, digests: tuple, hold: str | None) -> None:
    """Keep objects in the cache: they are never evicted while pinned under NAME."""
    ttl = _seconds(hold) if hold else None
    data = _guard(lambda: require_driver().cache_pin(name, list(digests), ttl=ttl))
    _show(data, "driver cache pin", [f"Pinned {len(digests)} objects under '{name}'" + (f" for {hold}." if hold else ".")])


def _seconds(text: str) -> float:
    units = {"s": 1, "m": 60, "h": 3600, "d": 86400}
    try:
        return float(text[:-1]) * units[text[-1]] if text[-1] in units else float(text)
    except (ValueError, IndexError):
        raise click.BadParameter(f"{text!r} is not a duration like 90m or 2h") from None


def _bytes(text: str) -> int:
    units = {"k": 1 << 10, "m": 1 << 20, "g": 1 << 30, "t": 1 << 40}
    try:
        return int(float(text[:-1]) * units[text[-1].lower()]) if text[-1].lower() in units else int(text)
    except (ValueError, IndexError):
        raise click.BadParameter(f"{text!r} is not a size like 500M or 20G") from None


@driver_cache.command("quota")
@click.argument("scope")
@click.argument("size", required=False)
def cache_quota_command(scope: str, size: str | None) -> None:
    """Show, set (SIZE like 20G) or lift (SIZE none) how much cache SCOPE, a workload or user, may hold."""
    remove = size is not None and size.lower() == "none"
    amount = None if size is None or remove else _bytes(size)
    data = _guard(lambda: require_driver().cache_quota(scope, amount, remove))
    cap = "no cap" if data["quota_bytes"] is None else _size_text(data["quota_bytes"])
    _show(data, "driver cache quota", [f"{scope}: holds {_size_text(data['used_bytes'])}, cap: {cap}."])


@driver_cache.command("priority")
@click.argument("priority", type=int)
@click.argument("digests", nargs=-1)
@click.option("--repo", default=None, help="Take every object of a version instead: a local folder, remote://NAME, or remote://REMOTE/NAME.")
@click.option("--ref", default=None, help="Branch, tag or commit of --repo. Default: HEAD of a local folder, main of a registry project.")
@click.option("--path", "paths", multiple=True, help="Only these files or folders of --repo (globs allowed).")
def cache_priority_command(priority: int, digests: tuple, repo: str | None, ref: str | None, paths: tuple) -> None:
    """Evict objects later (higher PRIORITY) or sooner (negative) than the rest; 0 is the default again."""
    from .driver_repo import open_spec

    api = require_driver()

    def run():
        if repo is None:
            if ref or paths:
                fail(None, "validation", "--ref and --path need --repo")
            return api.cache_priority(list(digests), priority)
        repository, _ = open_spec(repo)
        try:
            return api.cache_priority(list(digests), priority, repository, ref or ("main" if repo.startswith("remote://") else "HEAD"), list(paths))
        finally:
            close = getattr(repository, "close", None)
            if close:
                close()

    data = _guard(run)
    _show(data, "driver cache priority", [f"Set priority {priority} on {len(data['digests'])} objects."])


@driver_cache.command("unpin")
@click.argument("name")
@click.argument("digests", nargs=-1)
def cache_unpin_command(name: str, digests: tuple) -> None:
    """Let objects be evicted again. Without digests, everything pinned under NAME."""
    data = _guard(lambda: require_driver().cache_pin(name, list(digests), unpin=True))
    _show(data, "driver cache unpin", [f"Unpinned '{name}'."])


@driver.group("fs")
def driver_fs() -> None:
    """How the filesystem part sees stored files."""


@driver_fs.command("inspect")
@click.argument("path")
@click.option("--repo", default=".", show_default=True, help="A local folder or remote://NAME.")
@click.option("--ref", default=None, help="Branch, tag or commit. Default: HEAD of a local folder, main of a registry project.")
def driver_fs_inspect(path: str, repo: str, ref: str | None) -> None:
    """Say how one file of a version is stored and what can be read without the rest of it."""
    api = require_driver()
    version = ref or ("main" if repo.startswith("remote://") else "HEAD")
    data = _with_repository(repo, lambda repository, _scope: api.inspect_file(repository, path, version))
    packed = data["compressed_pieces"]
    _show(data, "driver fs inspect", [f"{data['path']}: {data['kind']}, {data['size']} bytes in {data['pieces']} piece(s)"
                                     + (f", {packed} of them stored compressed." if packed else "."),
                                     f"A read downloads {data['partial_access']}."])


@driver_cache.command("warm")
@click.option("--repo", required=True, help="A local folder, remote://NAME, or remote://REMOTE/NAME.")
@click.option("--ref", default=None, help="Branch, tag or commit. Default: HEAD of a local folder, main of a registry project.")
@click.option("--path", "paths", multiple=True, help="Only these files or folders (globs allowed).")
@click.option("--layer", "layers", multiple=True, help="Only these layers of layered files such as safetensors.")
@click.option("--archives", is_flag=True, help="Also read the member list of .zip and .tar files once, so mounts with --archives open them at once.")
def cache_warm_command(repo: str, ref: str | None, paths: tuple, layers: tuple, archives: bool) -> None:
    """Download a version's data into the cache ahead of time."""
    from .driver_repo import open_spec

    api = require_driver()

    def run():
        repository, scope = open_spec(repo)
        try:
            return api.cache_warm(repository, scope, ref or ("main" if repo.startswith("remote://") else "HEAD"), list(paths), list(layers), archives)
        finally:
            close = getattr(repository, "close", None)
            if close:
                close()

    data = _guard(run)
    if not data["ok"]:
        fail(None, "validation", f"{len(data['failed'])} of {data['pieces']} pieces could not be fetched: {data['failed'][0]}")
    _show(data, "driver cache warm", [f"{data['commit'][:12]}: {data['pieces']} pieces, {data['already_cached']} already cached, {data['fetched']} fetched."]
          + ([f"{data['indexed_archives']} archive lists kept."] if archives else []) + data["unreadable_archives"])


@driver.command("hardware")
@click.option("--tune", is_flag=True, help="Measure this machine (under a minute) and keep the fastest correct choices.")
@click.option("--show-choices", is_flag=True, help="Say in plain words what was chosen for each job and why.")
def driver_hardware(tune: bool, show_choices: bool) -> None:
    """Show this machine's processor, memory and graphics card, and what AV Driver uses them for."""
    data = _guard(lambda: require_driver().hardware(tune=tune))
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
    _show(data, "driver hardware", lines)


@driver.command("learn")
@click.argument("action", type=click.Choice(["status", "on", "off", "clear"]), default="status")
def driver_learn(action: str) -> None:
    """Fetch ahead what a workload read last time. Off unless you switch it on; what is learned stays on this PC."""
    data = _guard(lambda: require_driver().learning(action))
    lines = [f"Learned loading is {'on' if data['on'] else 'off'}: {data['workloads']} workloads, {data['parts']} parts remembered."]
    if data.get("off_reason"):
        lines.append(f"It switched itself off: {data['off_reason']}.")
    _show(data, "driver learn", lines)


@driver.group("peer")
def driver_peer() -> None:
    """Share verified pieces with your own computers. Off until you enable the peer module."""


PAUSED_NOTE = ("Paused: Windows marks this network as public, so nobody is answered. If this is your own network, set it to "
               "private in Windows settings.")


def _listen_note(address: str) -> str:
    note = f"This computer answers paired computers on {address}."
    if sys.platform == "win32":
        note += " Windows may ask about the firewall: allow private networks only. No rule is changed for you."
    return note


@driver_peer.command("pair")
@click.argument("code", required=False)
@click.option("--listen", metavar="ADDRESS:PORT", help="Where this computer can be reached: a private address.")
@click.option("--at", metavar="ADDRESS:PORT", help="Reach the other computer here instead, through a forwarded port.")
@click.option("--yes", is_flag=True, help="Pair without asking.")
def driver_peer_pair(code: str | None, listen: str | None, at: str | None, yes: bool) -> None:
    """Without CODE: print a one-time code. With the other computer's CODE: pair with it."""
    api = require_driver()
    if listen:
        _guard(lambda: api.peer_listen(listen))
    if not code:
        data = _guard(api.peer_code)
        _show(data, "driver peer pair", [PAUSED_NOTE if data["paused"] else _listen_note(data["address"]), "On the other computer, within ten minutes:",
                                         f"  av driver peer pair {data['code']}", f"This computer: {data['fingerprint'][:16]}"])
        return
    offer = _guard(lambda: api.peer_offer(code))
    question = f"Pair with the computer at {at or offer['address']} (certificate {offer['fingerprint'][:16]})?"
    if not yes and current_output_mode() != "json" and not click.confirm(question, default=False):
        raise click.Abort()
    data = _guard(lambda: api.peer_pair(code, at or ""))
    _show(data, "driver peer pair", [f"Paired with {data['name']} at {data['address']}. Nothing is shared until you say so: av driver peer share ."])


@driver_peer.command("list")
def driver_peer_list() -> None:
    """Paired computers and what you share."""
    data = _guard(lambda: require_driver().peer_list())
    lines = [f"Listening on {data['listen']}" if data["listen"] else "Not listening"]
    lines += [PAUSED_NOTE] if data["paused"] else []
    lines += [f"{p['name']}  {p['address'] or 'asks only'}  {p['fingerprint'][:16]}{'  REVOKED' if p['revoked'] else ''}" for p in data["peers"]]
    lines += [f"shared: {project} ({root})" for project, root in data["shares"].items()] or ["Nothing is shared."]
    _show(data, "driver peer list", lines)


@driver_peer.command("share")
@click.argument("repository", type=click.Path(exists=True, file_okay=False, path_type=str))
def driver_peer_share(repository: str) -> None:
    """Let paired computers ask for objects of this repository's commits."""
    data = _guard(lambda: require_driver().peer_share(os.path.abspath(repository)))
    _show(data, "driver peer share", [f"Paired computers may now ask for objects of {data['root']}."])


@driver_peer.command("unshare")
@click.argument("project")
def driver_peer_unshare(project: str) -> None:
    """Stop sharing a project (its id or its folder)."""
    data = _guard(lambda: require_driver().peer_unshare(project))
    _show(data, "driver peer unshare", [f"No longer sharing {data['project_id']}."])


@driver_peer.command("revoke")
@click.argument("name")
def driver_peer_revoke(name: str) -> None:
    """End a computer's access at once."""
    data = _guard(lambda: require_driver().peer_revoke(name))
    _show(data, "driver peer revoke", [f"{data['name']} can no longer ask for anything."])


@driver.group("fabric")
def driver_fabric() -> None:
    """One cache across a group of computers. Off until you enable the fabric module."""


def _fabric_lines(data: dict) -> list[str]:
    if not data["joined"]:
        return ["This computer is in no group."]
    lines = [f"{data['name']} ({data['role']}) on {data['listen']}, {data['copies']} copies of each object"]
    lines += [PAUSED_NOTE] if data["paused"] else []
    return lines + [f"  {m['name']}  {m['address']}  {m['state']}" for m in data["members"]]


@driver_fabric.command("create")
@click.option("--listen", required=True, metavar="ADDRESS:PORT", help="Where the other nodes reach this computer.")
@click.option("--name", default="", help="This node's name. Default: the computer's name.")
@click.option("--copies", default=2, show_default=True, type=click.IntRange(1, 3), help="Homes of each object.")
def driver_fabric_create(listen: str, name: str, copies: int) -> None:
    """Start a group with this computer as its authority. It serves the projects you share (av driver peer share)."""
    data = _guard(lambda: require_driver().fabric_create(listen, name, copies))
    _show(data, "driver fabric create", _fabric_lines(data) + ["Add a computer with: av driver fabric token"])


@driver_fabric.command("token")
def driver_fabric_token() -> None:
    """A one-time token with which another computer joins, valid for ten minutes."""
    data = _guard(lambda: require_driver().fabric_token())
    _show(data, "driver fabric token", ["On the other computer:", f"  av driver fabric join {data['token']} --listen ADDRESS:PORT"])


@driver_fabric.command("join")
@click.argument("token", required=False, default="")
@click.option("--listen", required=True, metavar="ADDRESS:PORT", help="Where the other nodes reach this computer.")
@click.option("--registry", default="", metavar="URL", help="Join the group a registry keeps (AV Main), as an admin.")
@click.option("--name", default="", help="This node's name. Default: the computer's name.")
def driver_fabric_join(token: str, listen: str, registry: str, name: str) -> None:
    """Join a group with its TOKEN, or the registry's group with --registry."""
    data = _guard(lambda: require_driver().fabric_join(listen, token, registry, name))
    _show(data, "driver fabric join", _fabric_lines(data))


@driver_fabric.command("status")
def driver_fabric_status() -> None:
    """This computer's place in the group and the health of the others."""
    data = _guard(lambda: require_driver().fabric_status())
    _show(data, "driver fabric status", _fabric_lines(data))


@driver_fabric.command("revoke")
@click.argument("name")
def driver_fabric_revoke(name: str) -> None:
    """Put a node out of the group at once."""
    data = _guard(lambda: require_driver().fabric_revoke(name))
    _show(data, "driver fabric revoke", [f"{data['name']} is out of the group."])


@driver_fabric.command("leave")
def driver_fabric_leave() -> None:
    """Leave the group and drop its certificate. When the owner leaves, the group has no authority any more."""
    data = _guard(lambda: require_driver().fabric_leave())
    _show(data, "driver fabric leave", ["Left the group."])


@driver.group("explorer")
def driver_explorer() -> None:
    """Entries in the file manager's right-click menu (opt-in, only for you)."""


@driver_explorer.command("install")
def driver_explorer_install() -> None:
    """Add "Mount this version", "Show differences" and "Unmount" to folders, and "Where did this come from?" to files."""
    data = _guard(lambda: require_driver().explorer("install"))
    _show(data, "driver explorer install", [f"Added {len(data['entries'])} menu entries. On Windows 11 they are under 'Show more options'."])


@driver_explorer.command("remove")
def driver_explorer_remove() -> None:
    """Take the entries away again."""
    data = _guard(lambda: require_driver().explorer("remove"))
    _show(data, "driver explorer remove", [f"Removed {data['removed']} menu entries."])


@driver_explorer.command("run")
@click.argument("action", type=click.Choice(["mount", "differences", "origin", "unmount"]))
@click.argument("path", type=click.Path(path_type=str))
def driver_explorer_run(action: str, path: str) -> None:
    """What a menu entry runs. It waits for Enter, so that the window can be read."""
    api = require_driver()
    target = os.path.abspath(path)
    try:
        if action == "mount":
            view = target.rstrip("\\/") + "-view"
            os.makedirs(view, exist_ok=True)
            data = _guard(lambda: api.mount(view, repo_root=target, repo=target))
            _show(data, "driver explorer run", [f"Mounted {target} at {view}"])
        elif action == "origin":
            from .cmd_fs import provenance_lines

            found = _guard(lambda: api.provenance(target))
            _show(found, "driver explorer run", provenance_lines(found))
        elif action == "differences":
            changes = _guard(lambda: api.overlay_diff(target))
            lines = [f"{kind}: {name}" for kind, names in changes.items() for name in names]
            _show(changes, "driver explorer run", lines or ["Nothing changed."])
        else:
            data = _guard(lambda: api.unmount(target))
            _show(data, "driver explorer run", [f"Unmounted {target}"])
    finally:
        if current_output_mode() != "json":
            click.pause("Press any key to close...")


@driver.group("kernel")
def driver_kernel() -> None:
    """The optional Linux module that reads finished files straight from disk (GPL-2.0, packaged apart)."""


@driver_kernel.command("status")
def driver_kernel_status() -> None:
    """Whether the module is installed and loaded. Every mount works without it."""
    data = _guard(lambda: require_driver().kernel_status())
    lines = ([f"Loaded: {'yes' if data['loaded'] else 'no'}", f"Installed with DKMS: {'yes' if data['installed'] else 'no'}"]
             if data["available"] else [])
    _show(data, "driver kernel status", lines + ([data["note"]] if data["note"] else []))


def _kernel_change(action: str, source: str | None, yes: bool) -> None:
    api = require_driver()
    plan = _guard(lambda: api.kernel_plan(action, source))
    if current_output_mode() != "json":
        click.echo("This adds a small kernel module (GPL-2.0) that only reads finished, verified files. It runs:"
                   if action == "install" else "This unloads and removes the module. It runs:")
        for command in plan["steps"]:
            click.echo("  " + " ".join(command))
    if not yes:
        if current_output_mode() == "json":
            fail(None, "validation", "pass --yes: this changes the running kernel")
        click.confirm("Go on?", abort=True)
    data = _guard(lambda: api.kernel_run(plan))
    _show({**data, "steps": plan["steps"]}, f"driver kernel {action}", ["Done." if action == "install" else "Removed."])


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
    data = _guard(lambda: require_driver().repair(action, repo))
    report = data.get("report") or {}
    lines = [f"Self-repair is {'on' if data['on'] else 'off'}; {len(data['repositories'])} repositories are watched."]
    if report:
        lines.append(f"Last check: {report['checked']} objects, {len(report['repaired'])} repaired, {len(report['lost'])} could not be saved.")
    for item in report.get("lost", []):
        used = ", ".join(f"{u['path']} ({u['commit'][:7]})" for u in item["used_by"][:5])
        lines.append(f"  lost {item['object'][:12]} in {item['repository']}: {used or 'no commit uses it'}")
    _show(data, f"driver repair {action}", lines)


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
    data = _guard(lambda: require_driver().safe_mode(action))
    lines = [f"Safe mode is {'ON' if data['safe'] else 'off'}."]
    if data["reason"]:
        lines.append(f"Last crash: {data['reason']} ({data['crashes']} recently). Log: {data['log']}")
    _show(data, f"driver safe-mode {action}", lines)


@driver_safe_mode.command("status")
def driver_safe_mode_status() -> None:
    """Is safe mode on, and why."""
    _safe_mode("status")


@driver_safe_mode.command("leave")
def driver_safe_mode_leave() -> None:
    """Leave safe mode. Only you can."""
    _safe_mode("leave")


@driver.command("capabilities")
def driver_capabilities() -> None:
    """What AV Driver can do here, by layer: the Driver, the edition, this repository and its remote."""
    from av_engine import editions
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
    from av_engine.fsutil import get_version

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
        lines += [f"  {'ok  ' if c['ok'] else 'FAIL'} {c['name']}: {c['detail']}" + (f"  -> {c['fix']}" if c["fix"] and not c["ok"] else "") for c in rows]
    lines += [f"fixed: {item}" for item in data["fixed"]]
    _show(data, "driver doctor", lines)


def _address_options(command):
    command = click.option("--require-pinned", is_flag=True, help="Refuse addresses that can move (branches and tags).")(command)
    command = click.option("--ref", help="For a digest in a registry project: the version to look in (default main).")(command)
    return click.option("--repo", help="The repository to use: a folder or remote://NAME (default: this folder's, else origin).")(command)


def _opened(url: str, repo: str | None, ref: str | None, require_pinned: bool):
    return _guard(lambda: require_driver().open_address(url, repo, ref, require_pinned))


@driver.command("benchmark")
@click.option("--quick", is_flag=True, help="A small data set and 3 runs: a check, not a result to publish.")
@click.option("--runs", type=click.IntRange(min=1), default=None, help="Runs per measurement (default 10, quick 3).")
@click.option("--plan-data", is_flag=True, help="The large data set: about 30 GiB of free disk and hours of time.")
@click.option("--save-json", "save_json", type=click.Path(dir_okay=False), default=None, help="Keep every raw value in this file.")
@click.option("--markdown", "markdown_path", type=click.Path(dir_okay=False), default=None, help="Write the tables to this file.")
@click.option("--budgets", type=click.Path(exists=True, dir_okay=False), default=None, help="Fail when a budget of this file is missed.")
def driver_benchmark(quick: bool, runs: int | None, plan_data: bool, save_json: str | None, markdown_path: str | None, budgets: str | None) -> None:
    """Read the same data five ways: local files, SDK, full download, mount with an empty and with a warm cache.

    Uses a scratch repository and a Driver folder of its own; your cache and mounts are not touched."""
    import json

    require_driver()
    from av_driver.bench import report, run

    say = (lambda _text: None) if current_output_mode() == "json" else click.echo
    result = _guard(lambda: run.benchmark(quick, runs, say, plan_data))
    table = report.markdown(result)
    for path, text in ((save_json, json.dumps(result, indent=2, sort_keys=True) + "\n"), (markdown_path, table)):
        if path:
            with open(path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
    wrong = []
    if budgets:
        with open(budgets, encoding="utf-8") as handle:
            wrong = report.over_budget(result, json.load(handle)["budgets"])
    if wrong:
        fail(None, "validation", "over budget: " + "; ".join(wrong))
    _show(result, "driver benchmark", table.splitlines())


@driver.command("resolve")
@click.argument("url")
@_address_options
def driver_resolve(url: str, repo: str | None, ref: str | None, require_pinned: bool) -> None:
    """Say what an av:// address names, pinned to its commit. Downloads no file content."""
    with _opened(url, repo, ref, require_pinned) as opened:
        data = _guard(opened.to_dict)
    _show(data, "driver resolve", [data["address"], f"{data['kind']}, {data['files']} file(s), {data['size']} bytes"])


@driver.command("open")
@click.argument("url")
@click.option("-o", "--output", "target", type=click.Path(dir_okay=False), help="Write to this file instead of the standard output.")
@_address_options
def driver_open(url: str, target: str | None, repo: str | None, ref: str | None, require_pinned: bool) -> None:
    """Fetch the file (or tensor) an av:// address names, verified, without a mount."""
    if target is None and current_output_mode() == "json":
        fail(None, "validation", "with --output json the content needs a file: add -o FILE")
    with _opened(url, repo, ref, require_pinned) as opened:
        if target is None:
            out = click.get_binary_stream("stdout")
            content = _guard(opened.read) if opened.address.tensor or opened.entry is None else None
            for block in [content] if content is not None else opened.version.blocks(opened.entry):
                out.write(block)
            return
        written = _guard(lambda: opened.save(Path(target)))
        data = {**_guard(opened.to_dict), "output": os.path.abspath(target), "written": written}
    _show(data, "driver open", [f"{data['address']} -> {target} ({written} bytes)"])


@driver.group("model")
def driver_model() -> None:
    """Models that running programs keep on the graphics card (sessions opened with a name)."""


def _control():
    require_driver()
    from av_driver.accel import control

    return control


@driver_model.command("list")
def driver_model_list() -> None:
    """List the named model sessions of this user."""
    rows = _guard(_control().sessions)
    _show({"sessions": rows}, "driver model list",
          [f"{r['name']:<20} {r['ref'][:12]:<12} {r['device']:<8} {r.get('path', '')} (pid {r['pid']})" for r in rows]
          or ["No program holds a named model."])


@driver_model.command("switch")
@click.argument("session")
@click.option("--ref", required=True, help="The version to switch to: a branch, tag or commit.")
def driver_model_switch(session: str, ref: str) -> None:
    """Switch SESSION to another version; only the tensors that differ are loaded."""
    data = _guard(lambda: _control().ask(session, {"do": "switch", "ref": ref}))
    _show(data, "driver model switch",
          [f"{session}: {data['loaded']} tensors loaded, {data['kept']} kept, {data['seconds'] * 1000:.0f} ms"])


@driver_model.command("release")
@click.argument("session")
def driver_model_release(session: str) -> None:
    """Free the graphics memory of SESSION; the program must switch again before it uses the model."""
    data = _guard(lambda: _control().ask(session, {"do": "release"}))
    _show(data, "driver model release", [f"{session}: the graphics memory is free."])


@driver.command("metrics")
@click.option("--listen", metavar="HOST:PORT", help="Serve /metrics there, for example 127.0.0.1:9477. Another host needs the token shown.")
@click.option("--off", is_flag=True, help="Stop serving metrics.")
def driver_metrics(listen, off) -> None:
    """Numbers for operators in Prometheus form. Off unless you switch them on."""
    if listen and off:
        fail(None, "validation", "--listen and --off exclude each other")
    api = require_driver()
    data = _guard(lambda: api.metrics(listen, off))
    if not data["enabled"]:
        lines = ["Metrics are off. Switch them on with: av driver metrics --listen 127.0.0.1:9477"]
    else:
        lines = [f"Metrics are served on http://{data['listen']}/metrics while the Driver runs."]
    if data["token"]:
        lines += ["Token, shown only now (send it as 'Authorization: Bearer TOKEN'):", data["token"]]
    if data["text"]:
        lines += ["", data["text"].rstrip()]
    _show(data, "driver metrics", lines)


@driver.group("job")
def job() -> None:
    """Sealed job inputs: pin the exact files, run against them, and check afterwards what was read."""


def _with_repository(repo: str, call):
    from .driver_repo import open_spec

    def run():
        repository, scope = open_spec(repo)
        try:
            return call(repository, scope)
        finally:
            close = getattr(repository, "close", None)
            if close:
                close()

    return _guard(run)


@job.command("seal")
@click.option("--repo", required=True, help="A local folder or remote://NAME.")
@click.option("--ref", required=True)
@click.option("-o", "--out", required=True, type=click.Path(dir_okay=False), help="The job file to write.")
@click.option("--days", type=float, default=30, show_default=True, help="The job expires after this long.")
def job_seal(repo, ref, out, days) -> None:
    """Pin a version, download and verify its files, protect them, and write the job file."""
    api = require_driver()
    data = _with_repository(repo, lambda repository, scope: api.job_seal(repository, scope, ref, repo, out, days))
    _show(data, "driver job seal", [f"Sealed {data['commit'][:12]}: {data['files']} files, {data['bytes']} bytes, job {data['job']}.",
                                    f"Wrote {data['path']}" + ("" if data["signed"] else
                                    " (unsigned: create a key with av registry keygen to make changes detectable elsewhere)")])


@job.command("run")
@click.argument("bundle", type=click.Path(dir_okay=False))
@click.argument("command", nargs=-1, required=True, type=click.UNPROCESSED)
@click.option("--repo", help="Where to read from, when it is not where the job was sealed.")
@click.option("--at", type=click.Path(file_okay=False), help="Mount folder. Default: a folder of the Driver's own.")
@click.option("--require-signed", is_flag=True)
@click.option("--signer", metavar="PUBLIC_KEY", help="Run only a job signed with this key.")
def job_run(bundle, command, repo, at, require_signed, signer) -> None:
    """Run COMMAND against exactly the sealed files: av driver job run job.json -- python train.py {mount}"""
    from .driver_repo import remote_spec

    api = require_driver()
    source = _guard(lambda: api.job_source(bundle, repo))
    resolved = (lambda: remote_spec(source, None)) if "://" in source else None
    data = _with_repository(source, lambda repository, _: api.job_run(bundle, list(command), repository, at, require_signed, signer,
                                                                     repo, resolved))
    if current_output_mode() == "json":
        emit_json(None, "driver job run", data=data)
    else:
        click.echo(f"Job {data['job']} ended with exit code {data['exit_code']}. Receipt: {data['receipt']}", err=True)
    if data["exit_code"]:
        raise SystemExit(data["exit_code"])


@job.command("verify")
@click.argument("bundle", type=click.Path(dir_okay=False))
@click.option("--repo", help="Also check the version against this repository.")
@click.option("--require-signed", is_flag=True)
@click.option("--signer", metavar="PUBLIC_KEY")
def job_verify(bundle, repo, require_signed, signer) -> None:
    """Check the job file and the receipt beside it."""
    api = require_driver()
    if repo:
        data = _with_repository(repo, lambda repository, _: api.job_verify(bundle, repository, require_signed, signer))
    else:
        data = _guard(lambda: api.job_verify(bundle, None, require_signed, signer))
    if not data["ok"]:
        fail(None, "integrity_failed", "; ".join(data["problems"]))
    read = "not run here yet" if data["files_read"] is None else f"{data['files_read']} of {data['files']} files read"
    _show(data, "driver job verify", [f"Job {data['job']}: in order, {read}, " + ("signed." if data["signed"] else "unsigned.")])


@job.command("release")
@click.argument("bundle", type=click.Path(dir_okay=False))
def job_release(bundle) -> None:
    """Free the protected space. A released job cannot run again."""
    api = require_driver()
    data = _guard(lambda: api.job_release(bundle))
    _show(data, "driver job release", [f"Released job {data['job']}."])


@driver.group("agent")
def driver_agent() -> None:
    """Agents that may use mounts, each with its own token."""


def _access():
    from av_driver.security import access

    return access


@driver_agent.command("create")
@click.argument("name")
@click.option("--expires-days", type=click.FloatRange(min=0, min_open=True), help="The token stops working after this many days.")
@click.option("--improver", help="An improver version (av improver): writable mounts only where its tool manifest allows.")
def agent_create(name: str, expires_days, improver) -> None:
    """Make an agent NAME. Its token is shown once; the agent sends it in AV_AGENT_TOKEN."""
    require_driver()
    data = _guard(lambda: _access().create(name, expires_days, improver))
    _show(data, "driver agent create",
          [f"Token for {name}, shown only now:", data["token"], "Give it to the agent as AV_AGENT_TOKEN. It may do nothing until a rule allows it:",
           f"  av driver access allow {name} --mount NAME --mode read-only"])


@driver_agent.command("list")
def agent_list() -> None:
    """List the agents."""
    require_driver()
    rows = _guard(_access().listing)
    _show({"agents": rows}, "driver agent list",
          [f"{r['name']:<24} {'expired' if r['expired'] else 'active'}" for r in rows] or ["There is no agent."])


@driver_agent.command("revoke")
@click.argument("name")
def agent_revoke(name: str) -> None:
    """End the agent's token and remove its rules."""
    require_driver()
    _guard(lambda: _access().revoke(name))
    _show({"name": name}, "driver agent revoke", [f"Revoked {name}."])


@driver.group("access")
def driver_access() -> None:
    """What each agent may do. Nothing is allowed until a rule says so; a deny wins."""


def _rule_line(rule: dict) -> str:
    return f"{'allow' if rule['allow'] else 'deny ':<5} {rule['agent']:<20} {rule['mount']:<30} {rule['mode'] or 'every mode'}"


def _rule_options(command):
    command = click.option("--mode", type=click.Choice(["read-only", "overlay", "commit"]),
                           help="Allow up to this; deny from this on. Default: everything.")(command)
    command = click.option("--mount", required=True, help="A mount's name, label (team=vision), path, av:// address or a pattern.")(command)
    return click.argument("agent")(command)


@driver_access.command("allow")
@_rule_options
def access_allow(agent: str, mount: str, mode) -> None:
    """Let AGENT use a mount."""
    require_driver()
    rule = _guard(lambda: _access().set_rule(agent, mount, True, mode))
    _show(rule, "driver access allow", [_rule_line(rule)])


@driver_access.command("deny")
@_rule_options
def access_deny(agent: str, mount: str, mode) -> None:
    """Keep AGENT away from a mount."""
    require_driver()
    rule = _guard(lambda: _access().set_rule(agent, mount, False, mode))
    _show(rule, "driver access deny", [_rule_line(rule)])


@driver_access.command("list")
def access_list() -> None:
    """List the rules."""
    require_driver()
    rows = _guard(_access().rules)
    _show({"rules": rows}, "driver access list", [_rule_line(r) for r in rows] or ["No rule is set: agents may do nothing."])


@driver.group("workload", cls=EditionGroup, edition_key="driver workload")
def driver_workload() -> None:
    """Named workloads and their limits; a mount with --workload NAME takes them."""


def _workloads():
    require_driver()
    from av_driver.core import workloads

    return workloads


def _workload_line(row: dict) -> str:
    limits = [f"{row['bandwidth_mbps']} Mbit/s" if "bandwidth_mbps" in row else "",
              f"cache {row['cache_gb']} GiB" if "cache_gb" in row else "", row.get("pattern", ""),
              f"shards {row['shards']}" if "shards" in row else "", f"seed {row['seed']}" if "seed" in row else ""]
    return f"{row['name']:<24} " + (", ".join(part for part in limits if part) or "no limits")


def _limit_options(command):
    command = click.option("--pattern", type=click.Choice(["sequential", "shard", "random"]), help="How it reads.")(command)
    command = click.option("--cache-gb", type=float, help="Most it may keep in the cache, in GiB.")(command)
    return click.option("--bandwidth-mbps", type=float, help="Most it may download, in Mbit/s.")(command)


@driver_workload.command("register")
@click.argument("name")
@_limit_options
def workload_register(name: str, bandwidth_mbps, cache_gb, pattern) -> None:
    """Add the workload NAME, or replace its limits."""
    row = _guard(lambda: _workloads().register(name, bandwidth_mbps=bandwidth_mbps, cache_gb=cache_gb, pattern=pattern))
    _show(row, "driver workload register", [_workload_line(row)])


@driver_workload.command("list")
def workload_list() -> None:
    """List the workloads."""
    rows = _guard(_workloads().listing)
    _show({"workloads": rows}, "driver workload list", [_workload_line(r) for r in rows] or ["No workload is registered."])


@driver_workload.command("limits")
@click.argument("name")
@_limit_options
def workload_limits(name: str, bandwidth_mbps, cache_gb, pattern) -> None:
    """Show the limits of NAME, or change the ones given (0 removes one)."""
    if bandwidth_mbps is None and cache_gb is None and pattern is None:
        row = _guard(lambda: _workloads().get(name))
    else:
        row = _guard(lambda: _workloads().set_limits(name, bandwidth_mbps=bandwidth_mbps, cache_gb=cache_gb, pattern=pattern))
    _show(row, "driver workload limits", [_workload_line(row)])


@driver_workload.command("train")
@click.argument("name")
@click.option("--pattern", type=click.Choice(["sequential", "shard", "random"]), required=True, help="How training reads.")
@click.option("--mount", "target", help="Also tell this running mount.")
@click.option("--seed", type=click.IntRange(min=0), help="The shuffle seed, for the PyTorch prefetch sampler.")
@click.option("--shards", help="Which files are shards, like 'data/*.tar' (default: files beside each other with one suffix).")
def workload_train(name: str, pattern: str, target, seed, shards) -> None:
    """Say how the workload NAME reads while training, so the right parts are fetched ahead."""
    workloads = _workloads()
    limits = {"pattern": pattern, "seed": seed, "shards": shards}

    def save() -> dict:
        if name not in workloads.load():
            return workloads.register(name, **limits)
        current = workloads.get(name)
        current.pop("name")
        return workloads.register(name, **{**current, **{k: v for k, v in limits.items() if v is not None}})

    row = _guard(save)
    lines = [_workload_line(row)]
    if target:
        api = require_driver()
        _guard(lambda: api.hint(target, pattern, shards))
        lines.append(f"The mount {target} fetches ahead that way now.")
    _show(row, "driver workload train", lines)


@driver_workload.command("remove")
@click.argument("name")
def workload_remove(name: str) -> None:
    """Remove the workload NAME."""
    _guard(lambda: _workloads().remove(name))
    _show({"name": name}, "driver workload remove", [f"Removed {name}."])


# -- the registry's side of workloads (AV Main) --------------------------------------------------------------------------

def _registry(command: str, method: str, path: str, body: dict | None = None, missing: str = "Not found."):
    return admin_http.call(ensure_repo(), command, method, path, json_body=body, missing=missing)


@driver.command("policy")
@click.argument("action", type=click.Choice(["show"]), default="show")
def driver_policy(action: str) -> None:
    """The company's rules for mounts of the registry (`av policy company set` changes them)."""
    data = _registry("driver policy show", "GET", "/api/driver/policy")
    rules = data.get("policy")
    _show(data, "driver policy show", [json.dumps(rules, indent=2) if rules else "No company rules for AV Driver."])


@driver_workload.group("issuer")
def workload_issuer() -> None:
    """Clusters whose service-account tokens the registry accepts."""


@workload_issuer.command("add")
@click.argument("name")
@click.option("--issuer", required=True, help="The cluster's issuer URL, as in its tokens.")
@click.option("--audience", default="aether-vault", show_default=True)
@click.option("--jwks-uri", help="Where its keys are. Default: found through the issuer.")
@click.option("--jwks-file", type=click.Path(exists=True, dir_okay=False), help="Its keys, for a cluster the registry cannot reach.")
def issuer_add(name, issuer, audience, jwks_uri, jwks_file) -> None:
    """Accept tokens of a cluster under NAME."""
    body = {"name": name, "issuer": issuer, "audience": audience, "jwks_uri": jwks_uri}
    if jwks_file:
        try:
            body["jwks"] = json.loads(Path(jwks_file).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            fail(None, "validation", f"cannot read {jwks_file}: {exc}")
    data = _registry("driver workload issuer add", "POST", "/api/workload/issuers", body)
    _show(data, "driver workload issuer add", [f"Added issuer {name}. Bind a service account: av driver workload bind --issuer {name} ..."])


@workload_issuer.command("list")
def issuer_list() -> None:
    """List the issuers."""
    rows = _registry("driver workload issuer list", "GET", "/api/workload/issuers")
    _show({"issuers": rows}, "driver workload issuer list",
          [f"{r['name']:<20} {r['issuer']}" for r in rows] or ["There is no issuer."])


@workload_issuer.command("remove")
@click.argument("name")
def issuer_remove(name) -> None:
    """Remove an issuer and its bindings."""
    data = _registry("driver workload issuer remove", "DELETE", f"/api/workload/issuers/{name}", missing=f"No issuer is named {name}.")
    _show(data, "driver workload issuer remove", [f"Removed issuer {name}."])


@driver_workload.command("bind")
@click.option("--issuer", required=True)
@click.option("--namespace", required=True)
@click.option("--service-account", required=True)
@click.option("--project", "project_id", required=True, help="The project id it may read.")
@click.option("--cache-gb", type=click.FloatRange(min=0, min_open=True))
@click.option("--bandwidth-mbps", type=click.FloatRange(min=0, min_open=True))
def workload_bind(issuer, namespace, service_account, project_id, cache_gb, bandwidth_mbps) -> None:
    """Let a service account read one project."""
    limits = {k: v for k, v in (("cache_gb", cache_gb), ("bandwidth_mbps", bandwidth_mbps)) if v is not None}
    data = _registry("driver workload bind", "POST", "/api/workload/bindings",
                     {"issuer": issuer, "namespace": namespace, "service_account": service_account, "project_id": project_id,
                      "limits": limits or None}, missing="No such issuer or project.")
    _show(data, "driver workload bind", [f"{namespace}/{service_account} may read project {project_id} (binding {data['id']})."])


@driver_workload.command("bindings")
def workload_bindings() -> None:
    """List which service accounts may read what."""
    rows = _registry("driver workload bindings", "GET", "/api/workload/bindings")
    _show({"bindings": rows}, "driver workload bindings",
          [f"{r['id']}  {r['issuer']}: {r['namespace']}/{r['service_account']} -> {r['project_id']}" for r in rows]
          or ["There is no binding."])


@driver_workload.command("unbind")
@click.argument("binding_id")
def workload_unbind(binding_id) -> None:
    """End a binding and the credentials made from it."""
    data = _registry("driver workload unbind", "DELETE", f"/api/workload/bindings/{binding_id}", missing="No such binding.")
    _show(data, "driver workload unbind", [f"Removed binding {binding_id}."])


@driver_workload.group("profile")
def workload_profile() -> None:
    """Named mount settings kept on the registry."""


@workload_profile.command("set")
@click.argument("name")
@click.option("--project", "project_id", required=True)
@click.option("--ref", "refs", multiple=True, required=True, help="A branch or tag it may mount; repeat for more.")
@click.option("--mode", type=click.Choice(["read-only", "overlay"]), default="read-only", show_default=True)
@click.option("--cache-gb", type=click.FloatRange(min=0, min_open=True))
@click.option("--bandwidth-mbps", type=click.FloatRange(min=0, min_open=True))
def profile_set(name, project_id, refs, mode, cache_gb, bandwidth_mbps) -> None:
    """Create or replace the profile NAME."""
    limits = {k: v for k, v in (("cache_gb", cache_gb), ("bandwidth_mbps", bandwidth_mbps)) if v is not None}
    data = _registry("driver workload profile set", "PUT", f"/api/driver/profiles/{name}",
                     {"project_id": project_id, "refs": list(refs), "mode": mode, "limits": limits or None})
    _show(data, "driver workload profile set", [f"Saved profile {name}."])


@workload_profile.command("list")
def profile_list() -> None:
    """List the profiles."""
    rows = _registry("driver workload profile list", "GET", "/api/driver/profiles")
    _show({"profiles": rows}, "driver workload profile list",
          [f"{r['name']:<20} {r['project_id']} {','.join(r['refs'])} {r['mode']}" for r in rows] or ["There is no profile."])


@workload_profile.command("remove")
@click.argument("name")
def profile_remove(name) -> None:
    """Remove a profile."""
    data = _registry("driver workload profile remove", "DELETE", f"/api/driver/profiles/{name}", missing="No such profile.")
    _show(data, "driver workload profile remove", [f"Removed profile {name}."])


# -- containers ----------------------------------------------------------------------------------------------------------

@driver.group("container")
def driver_container() -> None:
    """A version inside a Docker or Podman container."""


def _containers(engine: str | None, helper_image: str | None):
    require_driver()
    from av_driver.container import runtime
    from av_driver.core import state as state_mod
    from av_driver.errors import DriverError

    state = state_mod.load()
    if "container" not in state["modules"] or not state_mod.may_start(state):
        _driver_error(DriverError("module_disabled", "the container module is not enabled. Enable it with: av driver enable container"))
    return _guard(lambda: runtime.Containers(engine, helper_image=helper_image or runtime.HELPER_IMAGE))


def _container_repo(repo: str) -> dict:
    if "://" not in repo:
        return {"kind": "local", "root": os.path.abspath(repo)}
    from .driver_repo import remote_spec

    return remote_spec(repo, None)


def _container_options(command):
    for option in reversed((
        click.option("--image", required=True, help="The image to run."),
        click.option("--repo", required=True, help="A repository folder or remote://NAME."),
        click.option("--ref", default="HEAD", show_default=True),
        click.option("--mode", type=click.Choice(["auto", "bind", "helper", "staged"]), default="auto", show_default=True),
        click.option("--engine", type=click.Choice(["docker", "podman"])),
        click.option("--helper-image", help="The image of helper mode. Default: aether-vault-csi."),
        click.option("--guarantee", type=click.Choice(["on-demand", "strict", "offline", "complete"])),
        click.option("--cache-limit", help="Cache of this job, like 2G."),
        click.option("--bandwidth", help="Download limit of this job, like 100MB/s."),
    )):
        command = option(command)
    return command


def _mount_options(**values) -> dict:
    return {k: v for k, v in values.items() if v is not None}


@driver_container.command("run", context_settings={"ignore_unknown_options": True})
@_container_options
@click.option("--at", required=True, help="Where the version appears inside the container, like /data.")
@click.option("--engine-arg", "engine_args", multiple=True, help="Passed to `docker run`, one value each.")
@click.argument("command", nargs=-1, type=click.UNPROCESSED)
def container_run(image, repo, ref, mode, engine, helper_image, guarantee, cache_limit, bandwidth, at, engine_args, command) -> None:
    """Run COMMAND in IMAGE with a version at --at; everything made for it is removed afterwards."""
    containers = _containers(engine, helper_image)
    options = _mount_options(guarantee=guarantee, cache_limit=cache_limit, bandwidth=bandwidth)
    code = _guard(lambda: containers.run(_container_repo(repo), ref, image, at, list(command), mode, options, engine_args))
    if current_output_mode() == "json":
        emit_json(None, "driver container run", data={"exit_code": code})
    raise SystemExit(code)


@driver_container.command("mount")
@_container_options
def container_mount(image, repo, ref, mode, engine, helper_image, guarantee, cache_limit, bandwidth) -> None:
    """Make a version ready for your own `docker run`; it stays until `av driver container cleanup --job ID`."""
    containers = _containers(engine, helper_image)
    options = _mount_options(guarantee=guarantee, cache_limit=cache_limit, bandwidth=bandwidth)
    if mode in ("auto", "bind"):  # a bind mount would end with this command
        mode = "staged" if mode == "auto" else mode
    if mode == "bind":
        fail(None, "validation", "bind mode lives only as long as `av driver container run`; use helper or staged here")
    data = _guard(lambda: containers.prepare(_container_repo(repo), ref, image, mode, options))
    _show(data, "driver container mount", [f"Ready ({data['mode']}). Add to your run:  -v {data['source']}:/data:ro",
                                           f"Remove it with: av driver container cleanup --job {data['job']}"])


@driver_container.command("cleanup")
@click.option("--job", help="Remove this job's containers and volume.")
@click.option("--all", "everything", is_flag=True, help="Remove every job, running ones too.")
@click.option("--engine", type=click.Choice(["docker", "podman"]))
def container_cleanup(job, everything, engine) -> None:
    """Remove what jobs left behind, for example after a crash. Other containers are never touched."""
    containers = _containers(engine, None)
    from av_driver.core.runtime import pid_alive

    removed = _guard(lambda: containers.cleanup(pid_alive, job, everything))
    _show({"removed": removed}, "driver container cleanup", [f"Removed {len(removed)} job(s)."])


# -- Kubernetes (AV Main) ------------------------------------------------------------------------------------------------

@driver.group("kubernetes")
def driver_kubernetes() -> None:
    """Versions as volumes (CSI driver; installed with the chart deploy/helm/av-csi)."""


@driver_kubernetes.command("manifest")
@click.option("--server", required=True, help="The registry as the cluster reaches it.")
@click.option("--ref", default="main", show_default=True)
@click.option("--project", help="Needed when the service account is bound to several projects.")
@click.option("--service-account", default="default", show_default=True)
@click.option("--at", default="/data", show_default=True)
@click.option("--image", default="busybox:1.36", show_default=True)
def kubernetes_manifest(server, ref, project, service_account, at, image) -> None:
    """Print a pod that reads a version."""
    attributes = {"server": server, "ref": ref, **({"project": project} if project else {})}
    pod = {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": "av-reader"},
           "spec": {"serviceAccountName": service_account,
                    "containers": [{"name": "main", "image": image, "command": ["sleep", "3600"],
                                    "volumeMounts": [{"name": "version", "mountPath": at, "readOnly": True,
                                                      "mountPropagation": "HostToContainer"}]}],
                    "volumes": [{"name": "version", "csi": {"driver": "csi.aether-vault.io", "readOnly": True,
                                                            "volumeAttributes": attributes}}]}}
    _show({"manifest": pod}, "driver kubernetes manifest", [json.dumps(pod, indent=2)])


@driver_kubernetes.command("status")
@click.option("--context", help="The kubectl context. Default: the current one.")
def kubernetes_status(context) -> None:
    """Whether the CSI driver runs in the cluster."""
    command = ["kubectl", *(["--context", context] if context else []), "get", "pods", "--all-namespaces",
               "-l", "app.kubernetes.io/name=av-csi", "-o", "json"]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=30)
        items = json.loads(done.stdout)["items"] if done.returncode == 0 else None
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        done, items = None, None
    if items is None:
        fail(None, "validation", "cannot ask the cluster: " + ((done.stderr.strip()[:300] if done else "") or "is kubectl installed?"))
    pods = [{"name": p["metadata"]["name"], "namespace": p["metadata"]["namespace"], "phase": p["status"].get("phase"),
             "node": p["spec"].get("nodeName")} for p in items]
    _show({"installed": bool(pods), "pods": pods}, "driver kubernetes status",
          [f"{p['namespace']}/{p['name']}  {p['phase']}  {p['node']}" for p in pods]
          or ["The CSI driver is not installed: helm install av-csi deploy/helm/av-csi -n av-csi --create-namespace"])
