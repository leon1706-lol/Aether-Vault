"""Staging surface: config/add/file/unstage/status.

Bodies moved verbatim from main.py (Point-13 split). Patch-target names owned by
main.py (`_find_source_root`, `_update_readme_test_badge`) are accessed late-bound via
`_root.<name>` so test monkeypatching on the main namespace stays effective.
"""

import os
from pathlib import Path

import click

from av_engine import worktree
from av_engine.fsutil import RepoLock
from av_engine.ignore import iter_working_files
from av_engine.index import Index
from av_engine.objstore import repo_compresses  # noqa: E402
from av_engine.pending import load_pending_push
from av_engine.repo import load_config, save_config
from av_engine.staging import apply_stage_result, compare_meta_safe
from av_engine.status import compute_status
from av_engine.threads import configure_native_threads, effective_stage_workers, release_native_pool

from .core import (  # noqa: E402
    _compute_stage_result,  # noqa: E402
    current_output_mode,
    emit_json,
    ensure_repo,
    fail,
)


def _ordered_map(fn, items: list, workers: int):
    """`fn(item)` on `workers` threads, yielded in input order as each is ready; the first failing item (in
    that order) raises. `concurrent.futures` would cost every cold `add` its import of `logging`."""
    import threading

    done: dict = {}
    ready = threading.Condition()
    todo = iter(enumerate(items))

    def work():
        while True:
            with ready:
                number, item = next(todo, (None, None))
            if number is None:
                return
            try:
                outcome = (fn(item), None)
            except BaseException as exc:  # handed to the caller's thread
                outcome = (None, exc)
            with ready:
                done[number] = outcome
                ready.notify_all()

    threads = [threading.Thread(target=work) for _ in range(min(workers, len(items)))]
    for thread in threads:
        thread.start()
    try:
        for number in range(len(items)):
            with ready:
                ready.wait_for(lambda number=number: number in done)
                value, error = done.pop(number)
            if error is not None:
                raise error
            yield value
    finally:
        for thread in threads:
            thread.join()


@click.command()
@click.argument("value", type=int, required=False, default=None)
@click.option("--remote-url", default=None, help="Set the remote registry URL for this repo.")
@click.option("--name", "project_name", default=None, help="Rename this repo's project (display name only — does not change its project_id).")
@click.option("--compression", type=click.Choice(["on", "off"]), default=None,
              help="Compress large objects in this repo's local store on commit and fetch (default: off). "
                   "Existing objects are converted with `av gc --compress` / `--decompress`.")
@click.option("--author", default=None,
              help="Name recorded as the author of commits in this repo (AV_AUTHOR overrides it; default: anonymous).")
@click.option("--blocklists", type=click.Choice(["on", "off"]), default=None,
              help="Store 1 MiB block checksums for large files, so a part can be verified on its own (default: off).")
def config(value: int | None, remote_url: str | None, project_name: str | None, compression: str | None,
           author: str | None, blocklists: str | None) -> None:
    """Set the LFS threshold in MB, the remote registry URL, the project name and/or object compression.

    Run with no arguments to print the current configuration.
    """
    from av_engine import blocklist

    repo_root = ensure_repo()
    cfg = load_config(repo_root)
    json_mode = current_output_mode() == "json"

    if value is None and remote_url is None and project_name is None and compression is None and author is None and blocklists is None:
        if json_mode:
            emit_json(None, "config", data={
                "lfs_threshold_mb": cfg.get("lfs_threshold_mb"),
                "remote_url": cfg.get("remote_url"),
                "project_name": cfg.get("project_name"),
                "project_id": cfg.get("project_id"),
                "compression": "on" if repo_compresses(cfg) else "off",
                "author": cfg.get("author"),
                "blocklists": "on" if blocklist.enabled(cfg.get("blocklists")) else "off",
            })
            return
        click.echo(f"LFS threshold : {cfg.get('lfs_threshold_mb')} MB")
        click.echo(f"Remote URL    : {cfg.get('remote_url')}")
        click.echo(f"Project name  : {cfg.get('project_name')}")
        click.echo(f"Project ID    : {cfg.get('project_id')}")
        click.echo(f"Compression   : {'on' if repo_compresses(cfg) else 'off'}")
        click.echo(f"Author        : {cfg.get('author') or 'anonymous'}")
        click.echo(f"Block lists   : {'on' if blocklist.enabled(cfg.get('blocklists')) else 'off'}")
        return

    changed = {}
    if value is not None:
        cfg["lfs_threshold_mb"] = value
        changed["lfs_threshold_mb"] = value
        if not json_mode:
            click.secho(f"Configured LFS threshold to {value} MB", fg="green")
    first_remote = bool(remote_url) and not cfg.get("remote_url")
    if remote_url is not None:
        cfg["remote_url"] = remote_url
        changed["remote_url"] = remote_url
        if not json_mode:
            click.secho(f"Configured remote URL to {remote_url}", fg="green")
    if project_name is not None:
        cfg["project_name"] = project_name
        changed["project_name"] = project_name
        if not json_mode:
            click.secho(f"Configured project name to {project_name}", fg="green")

    if compression is not None:
        cfg["compress"] = compression
        changed["compression"] = compression
        if not json_mode:
            click.secho(f"Turned object compression {compression}", fg="green")
            convert = "--compress" if compression == "on" else "--decompress"
            click.echo(f"Objects already in the store are unchanged; convert them with `av gc {convert}`.")

    if author is not None:
        cfg["author"] = author.strip()
        changed["author"] = cfg["author"]
        if not json_mode:
            click.secho(f"Configured author to {cfg['author'] or 'anonymous'}", fg="green")

    if blocklists is not None:
        cfg["blocklists"] = blocklists
        changed["blocklists"] = blocklists
        if not json_mode:
            click.secho(f"Turned block checksums {blocklists} for new commits", fg="green")

    save_config(repo_root, cfg)
    if first_remote:
        from av_engine.sync import adopt_remote

        adopt_remote(repo_root)
    if json_mode:
        emit_json(None, "config", data={"changed": changed})


@click.command()
@click.argument("paths", nargs=-1, type=click.Path(exists=True))
@click.option("--threads", type=int, default=None,
              help="Worker threads for hashing/staging multiple files (default: auto, "
                   "sized to CPU count; also settable via AV_THREADS or .av/config "
                   "\"threads\"). 1 forces the old single-threaded code path.")
def add(paths: tuple, threads: int | None) -> None:
    """Add files (or directories) to the staging index."""
    repo_root = ensure_repo()
    idx = Index(repo_root)
    cfg = load_config(repo_root)
    threshold_bytes = cfg.get("lfs_threshold_mb", 50) * 1024 * 1024

    files_to_process: list[Path] = []
    resolved_root = repo_root.resolve()
    for p in paths:
        path_obj = Path(p).resolve()
        if not path_obj.is_relative_to(resolved_root):
            fail(None, "validation", f"Path '{p}' is outside the repository.", command="add",
                 data={"reason": "path_outside_repo"})
        if path_obj.is_file():
            files_to_process.append(path_obj)
        elif path_obj.is_dir():
            files_to_process.extend(iter_working_files(path_obj, repo_root=repo_root))

    from av_engine import attributes

    attr_rules = attributes.load_attributes(repo_root)

    # Phase A below is a pure os.stat() comparison against the index: a stat-unchanged file
    # never opens anything (a stub can't replace content without touching mtime, the trust
    # model compare_meta_safe uses everywhere). The pointer-stub check for the files that
    # remain runs on the staging workers, inside _compute_stage_result. (rel_path, fpath, file_type, existing_entry,
    # attr_flags) for every path that's new or genuinely changed, in the exact
    # deterministic order files_to_process already has (user's arg order, sorted within
    # each expanded directory -- see iter_working_files), so applying results in this same
    # order later is independent of how many threads computed them or which finished first.
    work: list[tuple[str, Path, str, dict | None, set]] = []
    for fpath in files_to_process:
        rel_path = str(fpath.relative_to(repo_root)).replace("\\", "/")
        existing_entry = idx.get_entry(rel_path)
        if existing_entry and compare_meta_safe(
            str(fpath), existing_entry["size"], existing_entry["mtime_ns"]
        ):
            continue
        work.append((
            rel_path, fpath, idx.classify_file(rel_path), existing_entry,
            attributes.flags_for(attr_rules, rel_path),
        ))

    if not work:
        # Nothing to hash/split/chunk at all -- skip configure_native_threads() too, so a
        # genuine no-op `av add` never pays for loading the aether_core extension either.
        if current_output_mode() == "json":
            emit_json(None, "add", data={"staged": [], "count": 0})
        return

    resolved_threads = configure_native_threads(repo_root, threads)
    # V1.6.3: the pool is also capped by free RAM / AV_STAGE_WORKERS_MAX -- each worker
    # can hold a layer buffer of AV_STAGE_BUFFER_MB, see development/MEMORY.md.
    pool_size = effective_stage_workers(resolved_threads)

    any_changed = False
    json_staged: list[dict] = []

    def _apply(result: dict | None) -> None:
        nonlocal any_changed
        if result is None:
            return
        any_changed = True
        apply_stage_result(idx, result)
        json_staged.append({
            "path": result["rel_path"],
            "type": result["file_type"],
            "hash": result["hash"],
            "size": result["size"],
        })

    if resolved_threads == 1 or len(work) < 2 or pool_size <= 1:
        # AV_THREADS=1 (or a single/no file) takes the literal old sequential path -- not
        # just "a pool of one" -- so a threading-suspected bug can be isolated by comparing
        # against this exact code path.
        for rel_path, fpath, file_type, existing, flags in work:
            _apply(_compute_stage_result(repo_root, threshold_bytes, fpath, rel_path, file_type, existing, flags))
    else:
        # _ordered_map returns results in INPUT order regardless of completion
        # order -- exactly what makes the apply loop deterministic across thread counts
        # and runs. Workers only do _compute_stage_result's pure per-file work
        # (hash/split/chunk/CAS-write); nothing here touches `idx` or prints except the
        # serial `_apply` on this thread.
        for result in _ordered_map(
            lambda item: _compute_stage_result(
                repo_root, threshold_bytes, item[1], item[0], item[2], item[3], item[4]
            ),
            work, pool_size,
        ):
            _apply(result)
        if os.environ.get("AV_DAEMON_SERVING") == "1":
            # Under the daemon the process outlives this command: don't leave the C++
            # pool's idle worker threads (and their stacks) around until the idle trim.
            release_native_pool()

    if any_changed:
        # Hashing can take long, so it runs unlocked; only these paths' entries are merged into
        # the index as it is now, or a concurrent writer's work would be overwritten.
        with RepoLock(repo_root):
            current = Index(repo_root)
            for item in json_staged:
                current.add_entry(item["path"], item["hash"], item["size"], 0, item["type"], auto_save=False)
                current.entries[item["path"]] = idx.entries[item["path"]]
            current.save()

    if current_output_mode() == "json":
        emit_json(None, "add", data={"staged": json_staged, "count": len(json_staged)})


@click.command()
@click.option("--cached", is_flag=True, default=False, help="Stop tracking only; keep the file on disk.")
@click.option("--force", is_flag=True, help="Delete files even when their content is in no commit (it is lost).")
@click.argument("paths", nargs=-1, required=True)
def rm(paths: tuple, cached: bool, force: bool) -> None:
    """Stop tracking PATHS and delete them; the next commit records the deletion.

    A file already gone from disk is accepted, so a pruned path can leave the tree. Directories
    remove every tracked path below them. Nothing changes unless every PATH matches.
    """
    repo_root = ensure_repo()
    try:
        selected = worktree.remove_tracked(repo_root, paths, cached=cached, force=force)
    except worktree.WorktreeError as exc:
        fail(None, "validation", exc.message, command="rm", data=exc.data)

    if current_output_mode() == "json":
        emit_json(None, "rm", data={"removed": selected, "count": len(selected), "cached": cached})
        return
    click.secho(f"Removed {len(selected)} file(s) from tracking; commit to record it.", fg="green")


_AVIGNORE_TEMPLATE = """\
# Aether-Vault ignore patterns — one glob per line, # for comments.
# Examples (uncomment or add your own):
# venv/
# __pycache__/
# node_modules/
# *.log
"""


@click.command()
@click.option("--avignore", "make_avignore", is_flag=True, default=False,
              help="Generate a .avignore template in the repo root.")
@click.option("--avattributes", "make_avattributes", is_flag=True, default=False,
              help="Generate a .avattributes template (per-path staging directives, "
                   "e.g. no-chunk / no-layer-split) in the repo root.")
def file(make_avignore: bool, make_avattributes: bool) -> None:
    """Generate scaffold files (.avignore, .avattributes) in the repo root.

    Each kind of generated file is its own flag, so more can be added later without
    restructuring this command.
    """
    from av_engine.attributes import ATTRIBUTES_TEMPLATE

    repo_root = ensure_repo()
    json_mode = current_output_mode() == "json"
    result: dict = {}

    if not make_avignore and not make_avattributes:
        if json_mode:
            emit_json(None, "file", data={"generated": {}})
            return
        click.secho(
            "Nothing to do — pass a flag, e.g. `av file --avignore` or `av file --avattributes`.",
            fg="yellow",
        )
        return

    if make_avignore:
        avignore_path = repo_root / ".avignore"
        if avignore_path.exists():
            result["avignore"] = "already_exists"
            if not json_mode:
                click.secho(f".avignore already exists at {avignore_path} — not overwriting.", fg="yellow")
        else:
            avignore_path.write_text(_AVIGNORE_TEMPLATE, encoding="utf-8")
            result["avignore"] = "written"
            if not json_mode:
                click.secho(f"Wrote {avignore_path}", fg="green")

    if make_avattributes:
        attrs_path = repo_root / ".avattributes"
        if attrs_path.exists():
            result["avattributes"] = "already_exists"
            if not json_mode:
                click.secho(f".avattributes already exists at {attrs_path} — not overwriting.", fg="yellow")
        else:
            attrs_path.write_text(ATTRIBUTES_TEMPLATE, encoding="utf-8")
            result["avattributes"] = "written"
            if not json_mode:
                click.secho(f"Wrote {attrs_path}", fg="green")

    if json_mode:
        emit_json(None, "file", data={"generated": result})


@click.command()
@click.argument("paths", nargs=-1)
def unstage(paths: tuple) -> None:
    """Unstage files staged by `av add`, without touching the working tree.

    Reverts each staged index entry back to its last-committed state (so it correctly shows up
    as "modified" again, or as untracked if it was never committed) — like `git reset` / `git
    restore --staged`, this only ever touches the index, never the working-tree files.
    """
    repo_root = ensure_repo()
    json_mode = current_output_mode() == "json"
    rel_paths, reason = worktree.unstage(repo_root, paths)
    if reason:
        if json_mode:
            emit_json(None, "unstage", data={"unstaged": [], "reason": reason})
            return
        click.secho("Nothing staged to unstage" if reason == "nothing_staged" else "None of the given paths are staged",
                    fg="yellow")
        return
    if json_mode:
        emit_json(None, "unstage", data={"unstaged": rel_paths})
        return
    click.secho(f"Unstaged {len(rel_paths)} file(s):", fg="green")
    for rel_path in rel_paths:
        click.echo(f"  {rel_path}")


@click.command()
def status() -> None:
    """Show the working tree status."""
    repo_root = ensure_repo()
    idx = Index(repo_root)

    head_path = repo_root / ".av" / "HEAD"
    branch = "detached"
    if head_path.exists():
        head_content = head_path.read_text().strip()
        if head_content.startswith("ref: refs/heads/"):
            branch = head_content.split("/")[-1]

    staged, modified, deleted, untracked = compute_status(repo_root, idx)

    merging = None
    if (repo_root / ".av" / "last_conflict.json").exists() or (repo_root / ".av" / "merge_state.json").exists():
        from av_engine import mergeflow

        merging = mergeflow.in_progress(repo_root)
    if current_output_mode() == "json":
        emit_json(
            None,
            "status",
            data={
                "branch": branch,
                "staged": sorted(staged),
                "modified": sorted(modified),
                "deleted": sorted(deleted),
                "untracked": sorted(untracked),
                "removed": sorted(idx.removed),
                "queued": len(load_pending_push(repo_root)),
                **({"merging": merging} if merging else {}),
            },
        )
        return

    staged, modified, deleted, untracked = map(sorted, (staged, modified, deleted, untracked))
    click.secho(f"On branch {branch}\n", bold=True)
    if merging:
        rest = (f"still conflicting: {', '.join(merging['unresolved'])}." if merging["unresolved"]
                else "every conflict is resolved.")
        click.secho(f"Merging {merging['target']}: {rest} `av merge --continue` or `av merge --abort`.\n", fg="yellow")

    if staged or idx.removed:
        click.secho("Changes to be committed:", fg="green")
        for f in staged:
            click.echo(f"  staged:   {f}")
        for f in sorted(idx.removed):
            click.echo(f"  removed:  {f}")
        click.echo("")
    if modified:
        click.secho("Changes not staged for commit:", fg="yellow")
        for f in modified:
            click.echo(f"  modified: {f}")
        click.echo("")
    if deleted:
        click.secho("Deleted files:", fg="red")
        for f in deleted:
            click.echo(f"  deleted:  {f}")
        click.echo("")
    if untracked:
        click.secho("Untracked files:", fg="red")
        for f in untracked:
            click.echo(f"  {f}")
        click.echo("")

    if not (staged or modified or deleted or untracked or idx.removed):
        click.secho("Nothing to commit, working tree clean", fg="green")
