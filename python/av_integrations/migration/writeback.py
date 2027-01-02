"""Sends what is new here back to the source of a two-way sync. Every write names the value it replaces, so a change made
there in the meantime is never overwritten."""
from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from av_integrations import remotes_io
from av_engine import objects
from av_engine import sync as av_sync

from . import export
from .state import MigrationError


def _new_commits(round_: Any, tip: str) -> tuple[list[str], dict[str, str]]:
    """(commits the source does not have, parents first; commit here -> revision there)."""
    there = {commit: source_id for source_id, commit in round_.state.done_revisions().items()}
    order: list[str] = []
    seen: set[str] = set()
    waiting = [(tip, False)]
    while waiting:
        commit, ready = waiting.pop()
        if ready:
            order.append(commit)
        elif commit not in seen and commit not in there:
            seen.add(commit)
            found = av_sync.load_local_commit(round_.repo_root, commit)
            if found is None:
                raise MigrationError(f"commit {commit[:12]} is not here; run `av fetch --all` first")
            waiting.append((commit, True))
            waiting += [(parent, False) for parent in found.get("parents") or []]
    return order, there


def ref(round_: Any, name: str, old_commit: str | None, new_commit: str | None) -> str:
    """Moves the branch or tag `name` in the source from where it was seen to `new_commit`."""
    if new_commit is None:
        raise MigrationError(f"{name} was deleted here; delete it in the source yourself if it should go")
    if round_.platform == "git":
        return _git(round_, name, old_commit, new_commit)
    if round_.platform == "huggingface":
        return _hub(round_, name, old_commit, new_commit)
    return _bucket(round_, name, old_commit, new_commit)


# -- Git ----------------------------------------------------------------------------------------------------------------

def _run(root: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(root), "-c", "core.autocrlf=false", *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    if done.returncode:
        raise MigrationError(f"git {args[0]} in the source failed: {done.stderr.strip()[-300:]}")
    return done.stdout.strip()


def _git(round_: Any, name: str, old_commit: str | None, new_commit: str) -> str:
    root = Path(round_.state.plan()["source"]["location"])
    order, there = _new_commits(round_, new_commit)
    bare = _run(root, "rev-parse", "--is-bare-repository") == "true"
    head = "" if bare else _run(root, "rev-parse", "--symbolic-full-name", "HEAD")
    full = f"refs/{name}"
    if head == full and _run(root, "status", "--porcelain", "--untracked-files=no"):
        raise MigrationError(f"{name} is checked out in the source with changes; commit them there first")
    scratch_ref = "refs/av-export/sync"
    made: dict[str, str] = {}
    with tempfile.TemporaryDirectory(prefix="av-sync-") as scratch, tempfile.TemporaryFile() as errors:
        marks_file = Path(scratch) / "marks"
        process = subprocess.Popen(["git", "-C", str(root), "fast-import", "--quiet", "--force",
                                    f"--export-marks={marks_file}"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                   stderr=errors)
        assert process.stdin is not None
        stream = export._Stream(round_.repo_root, root, process.stdin, Path(scratch), 50 * 1024 * 1024)  # type: ignore[arg-type]
        stream.store = root / ("" if bare else ".git") / "lfs" / "objects"
        stream.ref = scratch_ref
        marks: dict[str, int] = {}
        for commit in order:
            data = export._load(round_.repo_root, commit)
            parents: list[int | str] = [marks.get(p) or there[p] for p in data.get("parents") or []]
            marks[commit] = stream.commit(data, parents)
        process.stdin.close()
        if process.wait():
            errors.seek(0)
            raise MigrationError(f"git fast-import failed: {errors.read().decode('utf-8', 'replace').strip()[-300:]}")
        written = dict(line[1:].split(" ") for line in marks_file.read_text().splitlines()) if order else {}
        made = {commit: written[str(mark)] for commit, mark in marks.items()}
    if order:
        _run(root, "update-ref", "-d", scratch_ref)
    target = made.get(new_commit) or there[new_commit]
    old = there.get(old_commit or "", "0" * 40)
    if head == full:  # the files that are checked out follow
        if _run(root, "rev-parse", "HEAD") != old:
            raise MigrationError(f"{name} moved in the source in the meantime; run the sync again")
        _run(root, "reset", "-q", "--keep", target)
    else:
        _run(root, "update-ref", full, target, old)
    for commit, revision in made.items():
        round_.state.done(revision, commit)
    return f"{len(order)} commit(s)"


# -- Hugging Face -------------------------------------------------------------------------------------------------------

def _hub_api(source: Any) -> Any:
    from huggingface_hub import HfApi

    connection = source.context.connection
    return HfApi(endpoint=source._options()[0], token=(connection.secret or None) if connection else None)


def _hub(round_: Any, name: str, old_commit: str | None, new_commit: str) -> str:
    kind, short = name.split("/", 1)
    there = {commit: source_id for source_id, commit in round_.state.done_revisions().items()}
    if kind != "heads":
        raise MigrationError(f"{name}: only branches are sent back to the Hub")
    chain = [new_commit]
    while chain[-1] not in there:
        parents = export._load(round_.repo_root, chain[-1]).get("parents") or []
        if not parents:
            raise MigrationError(f"{name} does not continue anything the Hub has")
        chain.append(parents[0])
    if chain[-1] != old_commit:
        raise MigrationError(f"{name} does not continue the Hub's branch")
    from huggingface_hub import CommitOperationAdd, CommitOperationDelete

    api = _hub_api(round_.source.inner)
    repo_type, repo_id = round_.source.inner.repo[0][:-1], round_.source.inner.repo[1]
    previous, parent = export._load(round_.repo_root, chain.pop()), there[old_commit or ""]
    with tempfile.TemporaryDirectory(prefix="av-sync-") as scratch:
        for commit in reversed(chain):
            data = export._load(round_.repo_root, commit)
            tree, before = data["tree"], previous["tree"]
            operations: list[Any] = [
                CommitOperationAdd(path_in_repo=p, path_or_fileobj=str(
                    objects.read_committed_to_temp(round_.repo_root, p, tree[p], Path(scratch))))
                for p in sorted(tree) if before.get(p, {}).get("hash") != tree[p]["hash"]]
            operations += [CommitOperationDelete(path_in_repo=p) for p in sorted(set(before) - set(tree))]
            previous = data
            if operations:
                done = api.create_commit(repo_id, operations, repo_type=repo_type, revision=short, parent_commit=parent,
                                         commit_message=str(data.get("message", "")).split("\n")[0] or "(no message)")
                parent = done.oid
                round_.state.done(parent, commit)
    return f"{len(chain)} commit(s)"


# -- buckets ------------------------------------------------------------------------------------------------------------

def _bucket(round_: Any, name: str, old_commit: str | None, new_commit: str) -> str:
    old = export._load(round_.repo_root, old_commit)["tree"] if old_commit else {}
    new = export._load(round_.repo_root, new_commit)["tree"]
    send = {p: p in new for p in sorted({*old, *new}) if old.get(p, {}).get("hash") != new.get(p, {}).get("hash")}
    files(round_, send, new, old_commit)
    return f"{len(send)} file(s)"


def files(round_: Any, send: dict[str, bool], tree: dict[str, Any], there_commit: str | None) -> None:
    """Writes (True) and deletes (False) single objects, each only if it is still the version that `there_commit` took."""
    seen = next((source_id for source_id, commit in round_.state.done_revisions().items() if commit == there_commit
                 and source_id.startswith("snapshot-")), "")
    listing = round_.state.get(f"listing:{seen}")
    if listing is None:
        raise MigrationError("changes can only be sent to a bucket that was read without its object versions")
    store: remotes_io.Source = round_.source.inner.store
    try:
        versions = {entry.path: entry.version for entry in store.entries()}
        with tempfile.TemporaryDirectory(prefix="av-sync-") as scratch:
            for path, present in send.items():
                known = listing.get(path)
                expected = json.loads(known[4:])[2] if known else None
                if versions.get(path) != expected:
                    raise MigrationError(f"{path} changed in the source in the meantime; run the sync again")
                if present:
                    local = objects.read_committed_to_temp(round_.repo_root, path, tree[path], Path(scratch))
                    store.put(path, local, expected)
                elif expected is not None:
                    store.delete(path, expected)
    except remotes_io.SourceError as error:
        raise MigrationError(str(error)) from error
