"""av fs — mount a version of a repository as a folder (needs AV Driver with the `fs` module).

All click definitions live here; the work is done by `av_driver`, imported lazily."""
import re

from .cmd_driver import _guard, _show, require_driver
from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from .core import fail

SOURCE_OPTIONS = ("ref", "all_versions", "diff", "checkpoints", "source")
#: (option, options it cannot be combined with); checked pair by pair by tests/driver/core/test_cmd_fs.py.
EXCLUSIONS = (
    ("ref", ("all_versions", "diff", "checkpoints", "source")),
    ("all_versions", ("diff", "checkpoints", "source", "ref", "layout")),
    ("diff", ("checkpoints", "source", "ref", "all_versions", "layout")),
    ("checkpoints", ("source", "ref", "all_versions", "diff")),
    ("source", ("ref", "all_versions", "diff", "checkpoints")),
)
LABEL = re.compile(r"^[A-Za-z0-9_.-]{1,63}=[^\s=]{0,253}$")


def conflicts(opts: dict) -> str | None:
    """The first pair of options that cannot go together, as a sentence, or None. `opts` maps option names to their values
    (empty, False or None means not given)."""
    given = {key for key, value in opts.items() if value not in (None, False, "", ())}
    for name, others in EXCLUSIONS:
        for other in others:
            if name in given and other in given:
                return f"--{name.replace('_', '-')} cannot be combined with --{other.replace('_', '-')}"
    mode, adapter, guarantee = opts.get("mode"), opts.get("adapter"), opts.get("guarantee")
    if mode in ("overlay", "writeback"):
        for other in ("all_versions", "diff"):
            if other in given:
                return f"--mode {mode} cannot be combined with --{other.replace('_', '-')}"
        if adapter == "projfs":
            return f"--mode {mode} cannot be combined with --adapter projfs (Projected File System mounts are read-only)"
    if mode == "writeback" and guarantee == "offline":
        return "--mode writeback cannot be combined with --guarantee offline"
    if guarantee in ("strict", "complete") and opts.get("allow_unverified_commit"):
        return f"--guarantee {guarantee} cannot be combined with --allow-unverified-commit"
    if opts.get("layout") == "ollama" and "source" in given:
        return "--layout ollama cannot be combined with --source"
    if "source" in given and guarantee == "strict":
        return "--source cannot be combined with --guarantee strict (source data has no commit to verify against)"
    return None


@click.group()
def fs() -> None:
    """Mount a version of a repository as a folder (AV Driver)."""


@fs.command("mount")
@click.argument("path")
@click.option("--repo", default=None, help="A local folder, remote://NAME, or remote://REMOTE/NAME.")
@click.option("--ref", default=None, help="Branch, tag or commit to mount. Default: the current branch.")
@click.option("--mode", type=click.Choice(["read-only", "overlay", "writeback"]), default="read-only", show_default=True)
@click.option("--all-versions", is_flag=True, help="Show every branch, tag and commit as folders.")
@click.option("--checkpoints", default=None, metavar="BRANCH", help="An overlay that commits each finished checkpoint to BRANCH.")
@click.option("--diff", default=None, metavar="A..B", help="Show only what changed between two versions.")
@click.option("--source", default=None, metavar="URL", help="Mount data that is not in a repository (s3://, az://, gs://, https://, or a folder).")
@click.option("--layout", type=click.Choice(["huggingface", "comfyui", "ollama"]), default=None, help="Show the version the way an app expects it.")
@click.option("--guarantee", type=click.Choice(["on-demand", "strict", "offline", "complete"]), default="on-demand", show_default=True)
@click.option("--adapter", type=click.Choice(["dokany", "projfs"]), default=None, help="Windows filesystem adapter.")
@click.option("--allow-unverified-commit", is_flag=True, help="Mount a commit the registry cannot verify.")
@click.option("--name", default=None, help="A name that can be used instead of the path.")
@click.option("--label", "labels", multiple=True, metavar="KEY=VALUE")
@click.option("--archives", is_flag=True, help="Show the contents of .zip and .tar files as folders.")
@click.option("--rename-conflicts", is_flag=True, help="Add a visible suffix to names this platform cannot show side by side.")
@click.option("--cache-limit", default=None, help="Disk cache limit for this mount, for example 10GB.")
@click.option("--bandwidth", default=None, help="Bandwidth limit for this mount, for example 50MB/s.")
@click.option("--system", is_flag=True, help="A mount other users can see (needs an administrator).")
@click.option("--temporary", is_flag=True, help="Delete overlay changes when unmounted.")
@click.option("--sync", is_flag=True, help="Write-back: fsync returns only when the registry has the data.")
def fs_mount(path, repo, ref, mode, all_versions, checkpoints, diff, source, layout, guarantee, adapter, allow_unverified_commit,
             name, labels, archives, rename_conflicts, cache_limit, bandwidth, system, temporary, sync) -> None:
    """Mount a version of a repository (or other data) at PATH, as an ordinary folder."""
    options = dict(ref=ref, mode=mode, all_versions=all_versions, checkpoints=checkpoints, diff=diff, source=source, layout=layout,
                   guarantee=guarantee, adapter=adapter, allow_unverified_commit=allow_unverified_commit)
    clash = conflicts(options)
    if clash:
        fail(None, "validation", clash)
    for label in labels:
        if not LABEL.match(label):
            fail(None, "validation", f"--label needs KEY=VALUE with a simple key, got '{label}'")
    if not repo and not source:
        fail(None, "validation", "--repo is required (a folder, remote://NAME, or use --source)")
    api = require_driver()
    local_root = repo if repo and "://" not in repo else None
    data = _guard(lambda: api.mount(path, local_root, **{**options, "repo": repo, "name": name, "labels": list(labels),
                                                         "archives": archives, "rename_conflicts": rename_conflicts,
                                                         "cache_limit": cache_limit, "bandwidth": bandwidth, "system": system,
                                                         "temporary": temporary, "sync": sync}))
    _show(data, "fs mount", [f"Mounted {path}"])
