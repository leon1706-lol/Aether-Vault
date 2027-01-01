"""av edition — which edition is in effect, and switching between AV Lite and AV Main."""
import json
import subprocess
import tempfile
import sys

from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from .core import current_output_mode, emit_json, fail
from av_engine import fsutil
from av_engine import editions

LABELS = {"lite": "Lite", "main": "Main"}


def package_versions() -> dict:
    from importlib.metadata import PackageNotFoundError, version

    found = {}
    for name in ("aether-vault-lite", "aether-vault", "aether-vault-driver"):
        try:
            found[name] = version(name)
        except PackageNotFoundError:
            found[name] = None
    return found


def store_setting(value: str) -> None:
    """Writes `edition` into the user config; `auto` removes it. Other keys are kept."""
    path = fsutil.USER_CONFIG_DIR / "config.json"
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        config = {}
    if value == "auto":
        config.pop(editions.CONFIG_KEY, None)
    else:
        config[editions.CONFIG_KEY] = value
    fsutil.atomic_write_json(path, config)


def install_command() -> list[str]:
    """pip for AV Main at exactly the installed version, so no code changes underneath."""
    lite = package_versions()["aether-vault-lite"]
    requirement = f"aether-vault=={lite}" if lite else "aether-vault"
    return [sys.executable, "-m", "pip", "install", requirement]


def install_main(yes: bool, command: str) -> None:
    """Installs AV Main after a confirmation (required: `--yes` in JSON mode); raises through `fail` otherwise."""
    pip = install_command()
    shown = " ".join(f'"{part}"' if " " in part else part for part in pip)
    if not yes:
        if current_output_mode() == "json":
            fail(None, "validation", f"Installing AV Main needs --yes. It runs: {shown}", command=command)
        click.echo(f"AV Main is not installed. This runs:\n\n  {shown}\n")
        if not click.confirm("Install it now?", default=False):
            fail(None, "validation", "Not installed; still AV Lite.", command=command)
    # `python -m` and `-c` import from the current directory first; a received folder may hold a `pip.py`.
    with tempfile.TemporaryDirectory() as clean:
        done = subprocess.run(pip, capture_output=True, encoding="utf-8", errors="replace", cwd=clean)
        importable = subprocess.run([sys.executable, "-c", "import av_main"], capture_output=True, cwd=clean)
    if done.returncode != 0 or importable.returncode != 0:
        fail(None, "validation", "pip could not install AV Main; still AV Lite.\n" + done.stderr.strip()[-2000:],
             command=command)
    import importlib

    importlib.invalidate_caches()
    editions.main_installed.cache_clear()


@click.command()
@click.option("--set", "setting", type=click.Choice(editions.SETTINGS), default=None,
              help="Switch to AV Lite, AV Main (installs it after a confirmation) or back to automatic.")
@click.option("--yes", is_flag=True, help="With --set main: install without asking.")
def edition(setting: str | None, yes: bool) -> None:
    """Show which edition is in effect (AV Lite or AV Main), or switch it. Repositories are never converted."""
    if setting is not None:
        if setting == "main" and not editions.main_installed():
            install_main(yes, "edition")
        store_setting(setting)
    info = editions.describe()
    data = {**info, "packages": package_versions(), "low_memory_hint": low_memory_hint()}
    if current_output_mode() == "json":
        emit_json(None, "edition", data=data)
        return
    click.echo(f"Aether Vault Edition: {LABELS[info['edition']]}")
    click.echo(f"Selected by: {info['source']}")
    for name, version in data["packages"].items():
        click.echo(f"  {name}: {version or 'not installed'}")
    if info["note"]:
        click.secho(info["note"], fg="yellow")
    if data["low_memory_hint"]:
        click.echo(data["low_memory_hint"])
    if setting == "lite":
        click.echo("Nothing was uninstalled. `av edition --set main` switches back.")


def low_memory_hint() -> str | None:
    from av_engine.perfprofile import active_profile_name
    from av_engine.sysres import total_ram_mb

    total = total_ram_mb()
    if total and total < 8 * 1024 and active_profile_name() != "lowmem":
        return "This machine has less than 8 GB of memory: `av hardware profile --set lowmem` lowers av's footprint."
    return None
