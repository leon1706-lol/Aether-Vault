"""The `av driver` group and what its parts share."""
import click

from av_cli import driver_frame as host
from av_cli.core import EditionGroup


@click.group(cls=EditionGroup)
def driver() -> None:
    """Optional AV Driver: open any version as a folder, with a shared verified cache. Off until you enable it."""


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


def _with_repository(repo: str, call):
    from ...sdk.driver import driver_repo

    def run():
        repository, scope = driver_repo.open_spec(repo)
        try:
            return call(repository, scope)
        finally:
            close = getattr(repository, "close", None)
            if close:
                close()

    return host.guard(run)
