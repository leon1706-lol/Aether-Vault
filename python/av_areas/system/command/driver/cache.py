"""The shared verified cache and looking into a file without downloading it."""
import click

from av_cli import driver_frame as host, output
from av_cli.core import current_output_mode, fail

from .group import _with_repository, driver


@driver.group("cache")
def driver_cache() -> None:
    """The verified object cache."""


@driver_cache.command("status")
def cache_status() -> None:
    """Size, entries, pins, grants and damaged entries."""
    data = host.guard(lambda: host.require_driver().cache_stats())
    host.show(data, "driver cache status", [f"{data['objects']} objects, {output.size_text(data['bytes'])} of {output.size_text(data['budget'])}",
                                        f"{data['pins']} pinned, {data['grants']} grants, {data['leases']} open, {data['quarantined']} damaged set aside",
                                        f"{data.get('mount_indexes', 0)} mount indexes",
                                        f"Verification: {data['verify']}"])


@driver_cache.command("stats")
def cache_stats_command() -> None:
    """The same numbers as status, for scripts."""
    data = host.guard(lambda: host.require_driver().cache_stats())
    host.show(data, "driver cache stats", [f"{key}: {value}" for key, value in data.items()])


@driver_cache.command("clear")
@click.option("--yes", is_flag=True, help="Do not ask for confirmation.")
def cache_clear_command(yes: bool) -> None:
    """Drop every cached object that is not pinned or in use. Your repositories are not touched."""
    api = host.require_driver()
    if not yes and current_output_mode() != "json" and not click.confirm("Delete the cached objects?", default=False):
        raise click.Abort()
    data = host.guard(api.cache_clear)
    host.show(data, "driver cache clear", [f"Dropped {data['dropped']} objects, freed {output.size_text(data['freed_bytes'])}."])


@driver_cache.command("verify")
def cache_verify_command() -> None:
    """Re-hash every cached object and set damaged ones aside."""
    data = host.guard(lambda: host.require_driver().cache_verify())
    if data["damaged"]:
        fail(None, "integrity_failed", f"{len(data['damaged'])} of {data['checked']} cached objects were damaged and set aside "
             f"(first: {data['damaged'][0][:12]}); they are fetched again when read")
    host.show(data, "driver cache verify", [f"Checked {data['checked']}, damaged 0, missing {len(data['missing'])}."])


@driver_cache.command("pin")
@click.argument("name")
@click.argument("digests", nargs=-1, required=True)
@click.option("--for", "hold", default=None, help="End the pin by itself after this long, for example 2h or 90m.")
def cache_pin_command(name: str, digests: tuple, hold: str | None) -> None:
    """Keep objects in the cache: they are never evicted while pinned under NAME."""
    ttl = _seconds(hold) if hold else None
    data = host.guard(lambda: host.require_driver().cache_pin(name, list(digests), ttl=ttl))
    host.show(data, "driver cache pin", [f"Pinned {len(digests)} objects under '{name}'" + (f" for {hold}." if hold else ".")])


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
    data = host.guard(lambda: host.require_driver().cache_quota(scope, amount, remove))
    cap = "no cap" if data["quota_bytes"] is None else output.size_text(data["quota_bytes"])
    host.show(data, "driver cache quota", [f"{scope}: holds {output.size_text(data['used_bytes'])}, cap: {cap}."])


@driver_cache.command("priority")
@click.argument("priority", type=int)
@click.argument("digests", nargs=-1)
@click.option("--repo", default=None, help="Take every object of a version instead: a local folder, remote://NAME, or remote://REMOTE/NAME.")
@click.option("--ref", default=None, help="Branch, tag or commit of --repo. Default: HEAD of a local folder, main of a registry project.")
@click.option("--path", "paths", multiple=True, help="Only these files or folders of --repo (globs allowed).")
def cache_priority_command(priority: int, digests: tuple, repo: str | None, ref: str | None, paths: tuple) -> None:
    """Evict objects later (higher PRIORITY) or sooner (negative) than the rest; 0 is the default again."""
    from ...sdk.driver import driver_repo

    api = host.require_driver()

    def run():
        if repo is None:
            if ref or paths:
                fail(None, "validation", "--ref and --path need --repo")
            return api.cache_priority(list(digests), priority)
        repository, _ = driver_repo.open_spec(repo)
        try:
            return api.cache_priority(list(digests), priority, repository, ref or ("main" if repo.startswith("remote://") else "HEAD"), list(paths))
        finally:
            close = getattr(repository, "close", None)
            if close:
                close()

    data = host.guard(run)
    host.show(data, "driver cache priority", [f"Set priority {priority} on {len(data['digests'])} objects."])


@driver_cache.command("unpin")
@click.argument("name")
@click.argument("digests", nargs=-1)
def cache_unpin_command(name: str, digests: tuple) -> None:
    """Let objects be evicted again. Without digests, everything pinned under NAME."""
    data = host.guard(lambda: host.require_driver().cache_pin(name, list(digests), unpin=True))
    host.show(data, "driver cache unpin", [f"Unpinned '{name}'."])


@driver.group("fs")
def driver_fs() -> None:
    """How the filesystem part sees stored files."""


@driver_fs.command("inspect")
@click.argument("path")
@click.option("--repo", default=".", show_default=True, help="A local folder or remote://NAME.")
@click.option("--ref", default=None, help="Branch, tag or commit. Default: HEAD of a local folder, main of a registry project.")
def driver_fs_inspect(path: str, repo: str, ref: str | None) -> None:
    """Say how one file of a version is stored and what can be read without the rest of it."""
    api = host.require_driver()
    version = ref or ("main" if repo.startswith("remote://") else "HEAD")
    data = _with_repository(repo, lambda repository, _scope: api.inspect_file(repository, path, version))
    packed = data["compressed_pieces"]
    host.show(data, "driver fs inspect", [f"{data['path']}: {data['kind']}, {data['size']} bytes in {data['pieces']} piece(s)"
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
    from ...sdk.driver import driver_repo

    api = host.require_driver()

    def run():
        repository, scope = driver_repo.open_spec(repo)
        try:
            return api.cache_warm(repository, scope, ref or ("main" if repo.startswith("remote://") else "HEAD"), list(paths), list(layers), archives)
        finally:
            close = getattr(repository, "close", None)
            if close:
                close()

    data = host.guard(run)
    if not data["ok"]:
        fail(None, "validation", f"{len(data['failed'])} of {data['pieces']} pieces could not be fetched: {data['failed'][0]}")
    host.show(data, "driver cache warm", [f"{data['commit'][:12]}: {data['pieces']} pieces, {data['already_cached']} already cached, {data['fetched']} fetched."]
          + ([f"{data['indexed_archives']} archive lists kept."] if archives else []) + data["unreadable_archives"])
