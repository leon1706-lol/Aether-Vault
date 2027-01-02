"""av fs — mount a version of a repository as a folder (needs AV Driver with the `fs` module).

All click definitions live here; the work is done by `av_driver`, imported lazily."""
import re
import time

import click

from av_cli.driver_frame import driver_error as _driver_error, guard as _guard, require_driver, show as _show
from av_cli.core import fail, require_main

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
        if adapter == "kernel":
            return f"--mode {mode} cannot be combined with --adapter kernel (the kernel path is read-only)"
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
@click.option("--settle", type=click.FloatRange(min=0), default=None, help="With --checkpoints: seconds a file must be unchanged.")
@click.option("--diff", default=None, metavar="A..B", help="Show only what changed between two versions.")
@click.option("--source", default=None, metavar="URL", help="Mount data that is not in a repository (s3://, az://, gs://, https://, hf://, lakefs://, oci://, ollama:// or a folder).")
@click.option("--allow-private", is_flag=True, help="With --source: the address may be an internal one.")
@click.option("--layout", type=click.Choice(["huggingface", "comfyui", "ollama"]), default=None, help="Show the version the way an app expects it.")
@click.option("--layout-name", default=None, help="With --layout: the model's name in the app (Hugging Face: org--model).")
@click.option("--workload", default=None, help="The workload this mount is for: it takes the workload's limits.")
@click.option("--guarantee", type=click.Choice(["on-demand", "strict", "offline", "complete"]), default="on-demand", show_default=True)
@click.option("--adapter", type=click.Choice(["dokany", "projfs", "kernel"]), default=None,
              help="dokany or projfs (Windows); kernel (Linux with the avfs_lite module, read-only, downloads everything first).")
@click.option("--allow-unverified-commit", is_flag=True, help="Mount a commit the registry cannot verify.")
@click.option("--name", default=None, help="A name that can be used instead of the path.")
@click.option("--label", "labels", multiple=True, metavar="KEY=VALUE")
@click.option("--archives", is_flag=True, help="Show the contents of .zip and .tar files as folders.")
@click.option("--rename-conflicts", is_flag=True, help="Add a visible suffix to names this platform cannot show side by side.")
@click.option("--cache-limit", default=None, help="Disk cache limit for this mount, for example 10GB.")
@click.option("--bandwidth", default=None, help="Bandwidth limit for this mount, for example 50MB/s.")
@click.option("--system", is_flag=True, help="A mount other users can see (needs an administrator and --yes).")
@click.option("--yes", is_flag=True, help="Confirm --system.")
@click.option("--temporary", is_flag=True, help="Delete overlay changes when unmounted.")
@click.option("--sync", is_flag=True, help="Write-back: fsync returns only when the registry has the data.")
@click.option("--profile-name", default=None, help="Mount with the settings the registry keeps under this name (AV Main).")
@click.option("--allow-protected", is_flag=True, help="Write-back to main or master (a company must allow it too).")
@click.option("--unsent-limit", default=None, help="Write-back: writes wait when this much is not sent yet, for example 10GB.")
@click.pass_context
def fs_mount(ctx, path, repo, ref, mode, all_versions, checkpoints, settle, diff, source, layout, layout_name, workload, guarantee, adapter, allow_unverified_commit,
             name, labels, archives, rename_conflicts, cache_limit, bandwidth, system, temporary, sync, profile_name,
             allow_protected, unsent_limit, allow_private, yes) -> None:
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
    if repo and source:
        fail(None, "validation", "--source shows data outside a repository: not together with --repo")
    if system and not yes:
        fail(None, "validation", "--system lets every user of this computer read the folder: confirm with --yes")
    if allow_private and not source:
        fail(None, "validation", "--allow-private belongs to --source")
    api = require_driver()
    local_root = repo if repo and "://" not in repo else None
    from ..sdk.driver import driver_repo

    repo_spec = (lambda: driver_repo.remote_spec(repo, None)) if repo and "://" in repo else None  # resolved after the mount point is checked
    if profile_name:
        require_main("--profile-name", "fs mount")
        if not repo or not repo.startswith("remote://"):
            fail(None, "validation", "--profile-name needs --repo remote://NAME: profiles are kept on the registry")
        from ..sdk.driver import StorageError, driver_repo

        wanted = {"ref": ref, "mode": mode, "cache_limit": cache_limit, "bandwidth": bandwidth}
        try:  # not through `_guard`: what passes here carries the registry token, which must stay out of every other result
            limited = driver_repo.with_profile(profile_name, driver_repo.remote_spec(repo, None), wanted,
                                   ctx.get_parameter_source("mode") == click.core.ParameterSource.COMMANDLINE)
        except StorageError as error:
            _driver_error(error)
        ref, mode, cache_limit, bandwidth = limited["ref"], limited["mode"], limited["cache_limit"], limited["bandwidth"]
        options.update(ref=ref, mode=mode)
    data = _guard(lambda: api.mount(path, local_root, **{**options, "repo": repo, "repo_spec": repo_spec, "name": name, "labels": list(labels),
                                                         "archives": archives, "rename_conflicts": rename_conflicts,
                                                         "cache_limit": cache_limit, "bandwidth": bandwidth, "system": system,
                                                         "temporary": temporary, "sync": sync, "settle": settle,
                                                         "layout_name": layout_name, "workload": workload,
                                                         "allow_private": allow_private,
                                                         "allow_protected": allow_protected, "unsent_limit": unsent_limit}))
    lines = [f"Mounted {path}"]
    if data.get("note"):
        lines.append(f"This is {data['note']}: there is no commit behind it.")
    if data.get("missing"):
        lines.append(f"Not on this computer, so not readable while offline: {data['missing']} file(s)")
        lines += [f"  {name}" for name in data["missing_files"][:20]]
    if data.get("audited"):
        lines.append("Your company records mounts of this registry: who, which version, and when.")
    _show(data, "fs mount", lines)


@fs.command("unmount")
@click.argument("target")
@click.option("--discard", is_flag=True, help="Drop overlay changes that were not committed.")
def fs_unmount(target, discard) -> None:
    """Unmount a mount (by path, name or id). Running reads finish first."""
    api = require_driver()
    data = _guard(lambda: api.unmount(target, discard))
    lines = [f"Unmounted {data['path']}"]
    left = data.get("not_sent")
    if left:
        lines.append(f"NOT sent yet: {left['unsent_commits']} commit(s) and {len(left['local'])} changed file(s). They are kept: "
                     "mount the branch again, or run `av push`.")
    _show(data, "fs unmount", lines)


@fs.command("sync")
@click.argument("target")
@click.option("--wait", is_flag=True, help="Return only when the registry has everything.")
def fs_sync(target, wait) -> None:
    """Commit and send what a write-back mount holds, now."""
    api = require_driver()
    data = _guard(lambda: api.sync(target))
    while wait and (data["local"] or data["unsent_commits"]):
        time.sleep(1.0)
        data = _guard(lambda: api.sync(target))
    _show(data, "fs sync", _writeback_lines(data).strip().split("\n"))


@fs.command("refresh")
@click.argument("target")
def fs_refresh(target) -> None:
    """Look the ref (or the source's listing) up again. Refused while files of the mount are open."""
    api = require_driver()
    data = _guard(lambda: api.refresh(target))
    now = data["commit"][:12] or data["ref"]
    line = f"Refreshed {data['path']}: {now}" + (" (unchanged)" if data["commit"] and data["commit"] == data["previous_commit"] else "")
    _show(data, "fs refresh", [line])


@fs.command("adopt")
@click.argument("target")
@click.option("--into", required=True, metavar="REPO", help="The local repository that gets the commit.")
@click.option("-m", "--message", required=True)
@click.option("--branch", default=None, help="Default: adopt-NAME. The checked-out branch needs a folder without uncommitted changes.")
@click.option("--push", is_flag=True, help="Send the commit to the registry.")
def fs_adopt(target, into, message, branch, push) -> None:
    """Commit a data folder (`fs mount --source`) into a repository."""
    api = require_driver()
    data = _guard(lambda: api.adopt(target, into, message, branch, push))
    _show(data, "fs adopt", [f"Committed {data['files']} file(s) as {data['commit'][:12]} on {data['branch']}"])


def _writeback_lines(status) -> str:
    if not status:
        return ""
    if "branch" in status:
        lines = (f"\n  write-back to {status['branch']}: {len(status['local'])} file(s) not committed, "
                 f"{status['unsent_commits']} commit(s) not sent")
    else:  # a data folder: no commits
        lines = f"\n  write-back to the source: {len(status['local'])} file(s) not uploaded, {status['uploaded']} uploaded"
    lines += "" if status["online"] else " (offline)"
    lines += "".join(f"\n  conflict: {c['message']}" for c in status["conflicts"])
    return lines + (f"\n  last problem: {status['last_error']}" if status["last_error"] else "")


@fs.command("mounts")
def fs_mounts() -> None:
    """List the mounts that are active now."""
    api = require_driver()
    data = _guard(api.mounts)
    lines = [f"{m['path']}  {m['commit'][:12] or m['ref']}  {m['mode']}  ({m['open_files']} open)" for m in data] or ["Nothing is mounted."]
    _show({"mounts": data}, "fs mounts", lines)


@fs.command("status")
@click.argument("target", required=False)
def fs_status(target) -> None:
    """Show one mount, or all of them."""
    api = require_driver()
    data = _guard(api.mounts)
    if target:
        import os as _os

        path = _os.path.abspath(target)
        found = [m for m in data if target in (m["id"], m.get("name"), m["path"]) or path == m["path"]]
        if not found:
            fail(None, "validation", f"nothing is mounted as {target}")
        data = found
    lines = [f"{m['path']}: {m['repo']} @ {m['commit'][:12] or m['ref']} ({m['mode']}, {m['adapter']}), {m['open_files']} open"
             + "".join(f"\n  limit: {limit}" for limit in m.get("limits", []))
             + _checkpoint_lines(m.get("checkpoint_status")) + _writeback_lines(m.get("writeback_status")) for m in data] or ["Nothing is mounted."]
    _show({"mounts": data}, "fs status", lines)


def _attach(document: dict, root: str | None, run_id: str) -> dict:
    """Commits the receipt as `receipts/<run>.json` under the run, on a branch of its own that starts at the mounted
    commit: no branch the user works on moves."""
    import json as _json
    import os as _os
    import tempfile
    from pathlib import Path

    from av_cli.core import commit_tree_changes

    if not root or not _os.path.isdir(_os.path.join(root, ".av")):
        fail(None, "validation", "attaching needs a mount of a local repository")
    name = "".join(c if c.isalnum() or c in "-_" else "-" for c in run_id)
    branch, path = f"receipts-{name}", f"receipts/{name}.json"
    ref = Path(root) / ".av" / "refs" / "heads" / branch
    base = ref.read_text(encoding="utf-8").strip() if ref.is_file() else document.get("commit")
    with tempfile.TemporaryDirectory() as scratch:
        written = Path(scratch) / "receipt.json"
        written.write_text(_json.dumps(document, indent=2, sort_keys=True), encoding="utf-8", newline="\n")
        commit = commit_tree_changes(Path(root), base=base, branch=branch, changes={path: written}, message=f"receipt: {run_id}",
                                     run_id=run_id, tags=("receipt",))
    return {"run": run_id, "path": path, "branch": branch, "commit": commit}


@fs.command("plan")
@click.option("--repo", default=".", show_default=True, help="A local folder, remote://NAME, or remote://REMOTE/NAME.")
@click.option("--ref", default=None, help="Branch, tag or commit. Default: HEAD of a local folder, main of a registry project.")
@click.option("--path", "paths", multiple=True, help="Only these files or folders (globs allowed).")
def fs_plan(repo: str, ref: str | None, paths: tuple) -> None:
    """Say what a mount or warm-up would download; nothing is fetched."""
    from ..sdk.driver import driver_repo

    api = require_driver()

    def run():
        repository, scope = driver_repo.open_spec(repo)
        try:
            return api.cache_plan(repository, scope, ref or ("main" if repo.startswith("remote://") else "HEAD"), list(paths))
        finally:
            close = getattr(repository, "close", None)
            if close:
                close()

    data = _guard(run)
    _show(data, "fs plan", [f"{data['commit'][:12]}: {data['files']} files, {data['bytes']} bytes in {data['pieces']} pieces.",
                            f"Already here: {data['cached_pieces']} cached, {data['local_pieces']} in the repository. "
                            f"To download: {data['download_bytes']} bytes."])


@fs.command("receipt")
@click.argument("target")
@click.argument("file", required=False)
@click.option("--output-file", "-o", "out", default=None, help="Write the receipt to this file.")
@click.option("--sign", is_flag=True, help="Fail when the repository has no signing key (it is signed anyway when there is one).")
@click.option("--repo", default=None, help="With verify: the repository to check the files against.")
@click.option("--attach-run", "run_id", default=None, metavar="ID", help="Commit the receipt under this run (AV Main).")
def fs_receipt(target, file, out, sign, repo, run_id) -> None:
    """Write down what a mount served: `av fs receipt PATH`, or check one: `av fs receipt verify FILE`."""
    api = require_driver()
    import json as _json
    import os as _os

    if target == "verify" and file:
        result = _guard(lambda: api.verify_receipt(file, repo))
        lines = [f"{'Valid' if result['ok'] else 'NOT valid'}: {result['files']} files, signature {result['signature']}",
                 *result["problems"]]
        if not result["ok"]:
            fail(None, "integrity_failed", "; ".join(result["problems"]))
        _show(result, "fs receipt", lines)
        return
    if file:
        fail(None, "validation", "use: av fs receipt PATH, or av fs receipt verify FILE")
    if run_id:
        from av_cli.core import require_main

        require_main("Attaching a receipt to a run", "fs receipt", "av fs receipt PATH -o FILE writes it to a file.")
    document = _guard(lambda: api.receipt(target))
    root = document.get("repository")
    if root and _os.path.isdir(root) and "signature" not in document:
        from pathlib import Path

        from av_engine import casobj

        signature = casobj.sign_object(dict(document), Path(root))
        if signature is not None:
            document = {**document, "signature": dict(signature)}
    if sign and "signature" not in document:
        fail(None, "validation", "there is no signing key: create one with `av registry keygen`")
    if out:
        with open(out, "w", encoding="utf-8", newline="\n") as handle:
            _json.dump(document, handle, indent=2, sort_keys=True)
    if run_id:
        document = {**document, "attached": _attach(document, root, run_id)}
    lines = [f"{f['read']:<7} {f['path']}  {f['hash'][:12]}" for f in document["files"]] or ["Nothing has been read."]
    lines.append("signed" if "signature" in document else "not signed")
    _show(document, "fs receipt", lines)


def _checkpoint_lines(status) -> str:
    if not status:
        return ""
    lines = f"\n  checkpoints go to {status['branch']}: {len(status['commits'])} committed, {len(status['waiting'])} waiting"
    return lines + (f"\n  last problem: {status['last_error']}" if status["last_error"] else "")


@fs.command("diff")
@click.argument("target")
def fs_diff(target) -> None:
    """List what an overlay has added, changed and removed since it was mounted."""
    api = require_driver()
    data = _guard(lambda: api.overlay_diff(target))
    lines = [f"+ {p}" for p in data["added"]] + [f"~ {p}" for p in data["modified"]] + [f"- {p}" for p in data["removed"]] or ["No changes."]
    _show(data, "fs diff", lines)


@fs.command("commit")
@click.argument("target")
@click.option("-m", "--message", required=True, help="The commit message.")
@click.option("--branch", default=None, help="Branch to commit to (default: overlay-<mount name>).")
@click.option("--push", is_flag=True, help="Push to the registry right away.")
@click.option("--allow-open", is_flag=True, help="Commit although files are open in the mount.")
@click.option("--into", default=None, metavar="REPO",
              help="For a mount of a registry's project: the repository that takes the commit (a clone of it, or an empty folder).")
def fs_commit(target, message, branch, push, allow_open, into) -> None:
    """Turn an overlay's changes into one commit; the overlay then starts clean on it."""
    api = require_driver()
    data = _guard(lambda: api.overlay_commit(target, message, branch, push, allow_open, into))
    _show(data, "fs commit", [f"[{data['commit'][:7]}] {message}  ->  {data['branch']}"])


@fs.command("why")
@click.argument("file")
def fs_why(file: str) -> None:
    """Explain the last slow reads of a mounted file."""
    api = require_driver()
    data = _guard(lambda: api.why(file))
    lines = [f"{data['file']}: {data['reads']} reads, {data['bytes']} bytes, {data['serving_seconds']} s spent answering them, "
             f"{data['fetched_parts']} parts had to be fetched."]
    lines += [f"  {cause}: {seconds} s" for cause, seconds in data["seconds"].items()]
    lines.append(f"Mostly: {data['cause']}. {data['advice']}")
    _show(data, "fs why", lines)


@fs.command("provenance")
@click.argument("file")
def fs_provenance(file: str) -> None:
    """Show which commit and pieces a mounted file came from, and which were verified."""
    api = require_driver()
    data = _guard(lambda: api.provenance(file))
    _show(data, "fs provenance", provenance_lines(data))


def provenance_lines(data: dict) -> list[str]:
    lines = [f"{data['file']} of commit {data['commit'][:12]}"]
    if data.get("changed"):
        lines.append("Changed in this folder: these bytes are not part of the commit.")
    lines += [f"  {p['name'] or p['digest'][:12]}: {p['size']} bytes, {p['state']}" + (f" at {p['verified_at']}" if p["verified_at"] else "")
              for p in data["pieces"][:50]]
    if len(data["pieces"]) > 50:
        lines.append(f"  and {len(data['pieces']) - 50} more pieces (--output json lists all)")
    return lines


@fs.group("restore-point")
def fs_restore_point() -> None:
    """Earlier states of an editable folder: a mount in overlay or checkpoint mode. They stay on this PC."""


def _points(name: str, data: dict) -> None:
    import time as _time

    lines = [f"{p['id']:>4}  {_time.strftime('%Y-%m-%d %H:%M:%S', _time.localtime(p['time']))}  {p['reason']:<15} {p['bytes']} bytes"
             for p in data["points"]] or ["No restore point yet: one is made when something changed."]
    _show(data, f"fs restore-point {name}", lines)


@fs_restore_point.command("list")
@click.argument("target")
def fs_points_list(target: str) -> None:
    """The points of the folder, newest first."""
    api = require_driver()
    _points("list", _guard(lambda: api.restore_points(target)))


@fs_restore_point.command("create")
@click.argument("target")
def fs_points_create(target: str) -> None:
    """Remember the folder as it is now."""
    api = require_driver()
    _points("create", _guard(lambda: api.restore_points(target, "create")))


@fs_restore_point.command("restore")
@click.argument("target")
@click.option("--point", type=click.IntRange(min=1), default=None, help="The number from `list`; the newest one without it.")
@click.option("--yes", is_flag=True, help="Confirm: the folder goes back. The present state is saved as a point first.")
def fs_points_restore(target: str, point: int | None, yes: bool) -> None:
    """Put the folder back to a restore point."""
    api = require_driver()
    if not yes:
        fail(None, "validation", f"this puts {target} back to an earlier state (the present one is saved first); repeat with --yes")
    _points("restore", _guard(lambda: api.restore_points(target, "restore", point or 0)))


@fs.command("discard")
@click.argument("target")
@click.option("--yes", is_flag=True, help="Confirm: the changes are lost.")
def fs_discard(target, yes) -> None:
    """Throw away an overlay's changes."""
    api = require_driver()
    if not yes:
        changes = _guard(lambda: api.overlay_diff(target))
        count = sum(len(v) for v in changes.values())
        fail(None, "validation", f"discarding loses {count} change(s) in {target}; repeat with --yes to do it")
    data = _guard(lambda: api.overlay_discard(target))
    _show(data, "fs discard", [f"Discarded the changes in {data['path']}"])
