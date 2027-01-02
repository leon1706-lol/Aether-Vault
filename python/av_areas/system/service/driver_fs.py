"""Mounting a version as a folder, and what can be done with a mount."""
from __future__ import annotations

import json
import os
import re
import tempfile
import time
from pathlib import Path

from av_core.errors import AVError

from .. import contracts
from .driver_common import api, opened, version_of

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


def _refuse(message: str) -> None:
    raise AVError("validation", message)


def _main_only(context, what: str, command: str, hint: str = "") -> None:
    """A part of AV Main inside a command AV Lite has: the frame's `main_only` hook refuses."""
    hook = context.extra.get("main_only")
    if hook:
        hook(what, command, hint)
    elif context.edition == "lite":
        raise AVError("edition_required", f"{what} needs AV Main.")


def _with_profile(request: contracts.FsMount, options: dict) -> dict:
    """The settings the registry keeps under the profile's name, laid over what was asked for."""
    from ..sdk.driver import StorageError, driver_repo

    wanted = {name: getattr(request, name) for name in ("ref", "mode", "cache_limit", "bandwidth")}
    try:  # the spec carries the registry token, which must stay out of every other result
        limited = driver_repo.with_profile(request.profile_name, driver_repo.remote_spec(request.repo, None), wanted,
                                           request.mode_given)
    except StorageError as error:
        raise AVError(error.code, str(error)) from error
    options.update(ref=limited["ref"], mode=limited["mode"])
    return limited


def mount(request: contracts.FsMount, context) -> dict:
    options = {name: getattr(request, name) for name in (
        "ref", "mode", "all_versions", "checkpoints", "diff", "source", "layout", "guarantee", "adapter",
        "allow_unverified_commit")}
    clash = conflicts(options)
    if clash:
        _refuse(clash)
    for label in request.labels:
        if not LABEL.match(label):
            _refuse(f"--label needs KEY=VALUE with a simple key, got '{label}'")
    repo = request.repo
    if not repo and not request.source:
        _refuse("--repo is required (a folder, remote://NAME, or use --source)")
    if repo and request.source:
        _refuse("--source shows data outside a repository: not together with --repo")
    if request.system and not request.confirmed:
        _refuse("--system lets every user of this computer read the folder: confirm with --yes")
    if request.allow_private and not request.source:
        _refuse("--allow-private belongs to --source")
    driver = api(context)
    local_root = repo if repo and "://" not in repo else None
    from ..sdk.driver import driver_repo

    repo_spec = (lambda: driver_repo.remote_spec(repo, None)) if repo and "://" in repo else None  # resolved after the mount point is checked
    extra = {name: getattr(request, name) for name in (
        "name", "archives", "rename_conflicts", "cache_limit", "bandwidth", "system", "temporary", "sync", "settle",
        "layout_name", "workload", "allow_private", "allow_protected", "unsent_limit")}
    if request.profile_name:
        _main_only(context, "--profile-name", "fs mount")
        if not repo or not repo.startswith("remote://"):
            _refuse("--profile-name needs --repo remote://NAME: profiles are kept on the registry")
        limited = _with_profile(request, options)
        extra.update(cache_limit=limited["cache_limit"], bandwidth=limited["bandwidth"])
    return driver.mount(request.path, local_root, **{**options, **extra, "repo": repo, "repo_spec": repo_spec,
                                                      "labels": list(request.labels)})


def unmount(request: contracts.FsUnmount, context) -> dict:
    return api(context).unmount(request.target, request.discard)


def sync(request: contracts.FsSync, context) -> dict:
    """With `wait`, returns only when the registry has everything; `context.extra["sleep"]` waits between looks."""
    driver = api(context)
    data = driver.sync(request.target)
    pause = context.extra.get("sleep") or time.sleep
    while request.wait and (data["local"] or data["unsent_commits"]):
        pause(1.0)
        data = driver.sync(request.target)
    return data


def refresh(request: contracts.DriverAt, context) -> dict:
    return api(context).refresh(request.target)


def adopt(request: contracts.FsAdopt, context) -> dict:
    return api(context).adopt(request.target, request.into, request.message, request.branch, request.push)


def mounts(request: contracts.Nothing, context) -> dict:
    return {"mounts": api(context).mounts()}


def mount_status(request: contracts.FsStatus, context) -> dict:
    data = api(context).mounts()
    target = request.target
    if target:
        path = os.path.abspath(target)
        found = [m for m in data if target in (m["id"], m.get("name"), m["path"]) or path == m["path"]]
        if not found:
            _refuse(f"nothing is mounted as {target}")
        data = found
    return {"mounts": data}


def plan(request: contracts.FsPlan, context) -> dict:
    driver = api(context)
    with opened(request.repo) as (repository, scope):
        return driver.cache_plan(repository, scope, version_of(request.repo, request.ref), list(request.paths))


def verify_receipt(request: contracts.FsVerifyReceipt, context) -> dict:
    result = api(context).verify_receipt(request.file, request.repo)
    if not result["ok"]:
        raise AVError("integrity_failed", "; ".join(result["problems"]))
    return result


def _attach(document: dict, root: str | None, run_id: str) -> dict:
    """Commits the receipt as `receipts/<run>.json` under the run, on a branch of its own that starts at the mounted
    commit: no branch the user works on moves."""
    if not root or not os.path.isdir(os.path.join(root, ".av")):
        _refuse("attaching needs a mount of a local repository")
    name = "".join(c if c.isalnum() or c in "-_" else "-" for c in run_id)
    from av_engine.treecommit import commit_tree_changes

    branch, path = f"receipts-{name}", f"receipts/{name}.json"
    ref = Path(root) / ".av" / "refs" / "heads" / branch
    base = ref.read_text(encoding="utf-8").strip() if ref.is_file() else document.get("commit")
    with tempfile.TemporaryDirectory() as scratch:
        written = Path(scratch) / "receipt.json"
        written.write_text(json.dumps(document, indent=2, sort_keys=True), encoding="utf-8", newline="\n")
        commit = commit_tree_changes(Path(root), base=base, branch=branch, changes={path: written},
                                     message=f"receipt: {run_id}", run_id=run_id, tags=("receipt",))
    return {"run": run_id, "path": path, "branch": branch, "commit": commit}


def receipt(request: contracts.FsReceipt, context) -> dict:
    from av_engine import casobj

    driver = api(context)
    if request.run_id:
        _main_only(context, "Attaching a receipt to a run", "fs receipt", "av fs receipt PATH -o FILE writes it to a file.")
    document = driver.receipt(request.target)
    root = document.get("repository")
    if root and os.path.isdir(root) and "signature" not in document:
        signature = casobj.sign_object(dict(document), Path(root))
        if signature is not None:
            document = {**document, "signature": dict(signature)}
    if request.sign and "signature" not in document:
        _refuse("there is no signing key: create one with `av registry keygen`")
    if request.out:
        with open(request.out, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(document, handle, indent=2, sort_keys=True)
    if request.run_id:
        document = {**document, "attached": _attach(document, root, request.run_id)}
    return document


def overlay_diff(request: contracts.DriverAt, context) -> dict:
    return api(context).overlay_diff(request.target)


def overlay_commit(request: contracts.FsCommit, context) -> dict:
    return api(context).overlay_commit(request.target, request.message, request.branch, request.push, request.allow_open,
                                       request.into)


def why(request: contracts.DriverAt, context) -> dict:
    return api(context).why(request.target)


def provenance(request: contracts.DriverAt, context) -> dict:
    return api(context).provenance(request.target)


def restore_points(request: contracts.DriverAt, context) -> dict:
    return api(context).restore_points(request.target)


def create_restore_point(request: contracts.DriverAt, context) -> dict:
    return api(context).restore_points(request.target, "create")


def restore(request: contracts.FsRestore, context) -> dict:
    return api(context).restore_points(request.target, "restore", request.point or 0)


def discard(request: contracts.DriverAt, context) -> dict:
    return api(context).overlay_discard(request.target)
