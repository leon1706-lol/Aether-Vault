"""av fs — mount a version of a repository as a folder (needs AV Driver with the `fs` module).

All click definitions live here; the work is the system area's, in `service/driver_fs.py`."""
import time

import click

from av_cli import frame
from av_cli.driver_frame import guard as _guard, require_driver, show as _show
from av_cli.core import fail, require_main

from .. import area, contracts
from ..service.driver_fs import conflicts

__all__ = ["conflicts", "fs", "provenance_lines"]


def _run(operation, request=None, **hooks):
    return _guard(lambda: frame.run(operation, request or contracts.Nothing(), driver=require_driver, **hooks))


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
def fs_mount(ctx, path, yes, labels, **options) -> None:
    """Mount a version of a repository (or other data) at PATH, as an ordinary folder."""
    given = ctx.get_parameter_source("mode") == click.core.ParameterSource.COMMANDLINE
    data = _run(area.FS_MOUNT, contracts.FsMount(path, labels=labels, confirmed=yes, mode_given=given, **options),
                main_only=require_main)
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
    data = _run(area.FS_UNMOUNT, contracts.FsUnmount(target, discard))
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
    data = _run(area.FS_SYNC, contracts.FsSync(target, wait), sleep=time.sleep)
    _show(data, "fs sync", _writeback_lines(data).strip().split("\n"))


@fs.command("refresh")
@click.argument("target")
def fs_refresh(target) -> None:
    """Look the ref (or the source's listing) up again. Refused while files of the mount are open."""
    data = _run(area.FS_REFRESH, contracts.DriverAt(target))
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
    data = _run(area.FS_ADOPT, contracts.FsAdopt(target, into, message, branch, push))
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
    data = _run(area.FS_MOUNTS)
    lines = [f"{m['path']}  {m['commit'][:12] or m['ref']}  {m['mode']}  ({m['open_files']} open)" for m in data["mounts"]] or ["Nothing is mounted."]
    _show(data, "fs mounts", lines)


@fs.command("status")
@click.argument("target", required=False)
def fs_status(target) -> None:
    """Show one mount, or all of them."""
    data = _run(area.FS_STATUS, contracts.FsStatus(target))
    lines = [f"{m['path']}: {m['repo']} @ {m['commit'][:12] or m['ref']} ({m['mode']}, {m['adapter']}), {m['open_files']} open"
             + "".join(f"\n  limit: {limit}" for limit in m.get("limits", []))
             + _checkpoint_lines(m.get("checkpoint_status")) + _writeback_lines(m.get("writeback_status")) for m in data["mounts"]] or ["Nothing is mounted."]
    _show(data, "fs status", lines)


@fs.command("plan")
@click.option("--repo", default=".", show_default=True, help="A local folder, remote://NAME, or remote://REMOTE/NAME.")
@click.option("--ref", default=None, help="Branch, tag or commit. Default: HEAD of a local folder, main of a registry project.")
@click.option("--path", "paths", multiple=True, help="Only these files or folders (globs allowed).")
def fs_plan(repo: str, ref: str | None, paths: tuple) -> None:
    """Say what a mount or warm-up would download; nothing is fetched."""
    data = _run(area.FS_PLAN, contracts.FsPlan(repo, ref, paths))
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
    require_driver()
    if target == "verify" and file:
        result = _run(area.FS_VERIFY_RECEIPT, contracts.FsVerifyReceipt(file, repo))
        lines = [f"{'Valid' if result['ok'] else 'NOT valid'}: {result['files']} files, signature {result['signature']}",
                 *result["problems"]]
        _show(result, "fs receipt", lines)
        return
    if file:
        fail(None, "validation", "use: av fs receipt PATH, or av fs receipt verify FILE")
    document = _run(area.FS_RECEIPT, contracts.FsReceipt(target, out, sign, run_id), main_only=require_main)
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
    data = _run(area.FS_DIFF, contracts.DriverAt(target))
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
    data = _run(area.FS_COMMIT, contracts.FsCommit(target, message, branch, push, allow_open, into))
    _show(data, "fs commit", [f"[{data['commit'][:7]}] {message}  ->  {data['branch']}"])


@fs.command("why")
@click.argument("file")
def fs_why(file: str) -> None:
    """Explain the last slow reads of a mounted file."""
    data = _run(area.FS_WHY, contracts.DriverAt(file))
    lines = [f"{data['file']}: {data['reads']} reads, {data['bytes']} bytes, {data['serving_seconds']} s spent answering them, "
             f"{data['fetched_parts']} parts had to be fetched."]
    lines += [f"  {cause}: {seconds} s" for cause, seconds in data["seconds"].items()]
    lines.append(f"Mostly: {data['cause']}. {data['advice']}")
    _show(data, "fs why", lines)


@fs.command("provenance")
@click.argument("file")
def fs_provenance(file: str) -> None:
    """Show which commit and pieces a mounted file came from, and which were verified."""
    data = _run(area.FS_PROVENANCE, contracts.DriverAt(file))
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
    lines = [f"{p['id']:>4}  {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(p['time']))}  {p['reason']:<15} {p['bytes']} bytes"
             for p in data["points"]] or ["No restore point yet: one is made when something changed."]
    _show(data, f"fs restore-point {name}", lines)


@fs_restore_point.command("list")
@click.argument("target")
def fs_points_list(target: str) -> None:
    """The points of the folder, newest first."""
    _points("list", _run(area.FS_RESTORE_POINTS, contracts.DriverAt(target)))


@fs_restore_point.command("create")
@click.argument("target")
def fs_points_create(target: str) -> None:
    """Remember the folder as it is now."""
    _points("create", _run(area.FS_NEW_RESTORE_POINT, contracts.DriverAt(target)))


@fs_restore_point.command("restore")
@click.argument("target")
@click.option("--point", type=click.IntRange(min=1), default=None, help="The number from `list`; the newest one without it.")
@click.option("--yes", is_flag=True, help="Confirm: the folder goes back. The present state is saved as a point first.")
def fs_points_restore(target: str, point: int | None, yes: bool) -> None:
    """Put the folder back to a restore point."""
    require_driver()
    if not yes:
        fail(None, "validation", f"this puts {target} back to an earlier state (the present one is saved first); repeat with --yes")
    _points("restore", _run(area.FS_RESTORE, contracts.FsRestore(target, point)))


@fs.command("discard")
@click.argument("target")
@click.option("--yes", is_flag=True, help="Confirm: the changes are lost.")
def fs_discard(target, yes) -> None:
    """Throw away an overlay's changes."""
    require_driver()
    if not yes:
        changes = _run(area.FS_DIFF, contracts.DriverAt(target))
        count = sum(len(v) for v in changes.values())
        fail(None, "validation", f"discarding loses {count} change(s) in {target}; repeat with --yes to do it")
    data = _run(area.FS_DISCARD, contracts.DriverAt(target))
    _show(data, "fs discard", [f"Discarded the changes in {data['path']}"])
