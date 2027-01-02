"""Reading history: one commit, the reflog, and what a commit or the index holds."""
from __future__ import annotations

import os
from pathlib import Path

from av_core.errors import AVError
from av_engine.callsite import repository
from av_engine.ignore import iter_working_files
from av_engine.index import Index
from av_engine.materialize import resolve_rev
from av_engine.status import compute_status

from .. import contracts


def commit_of(repo_root: Path, rev: str) -> tuple[str, dict]:
    from av_engine.handoff import load_commit

    commit_hash = resolve_rev(repo_root, rev)
    commit = load_commit(repo_root, commit_hash)
    if commit is None:
        raise AVError("validation", f"Commit '{rev}' is not stored locally.")
    return commit_hash, commit


def signature_status(commit: dict) -> str:
    if not isinstance(commit.get("signature"), dict):
        return "unsigned"
    from av_core.signing import SigningUnavailable, verify_signature

    try:
        ok, _ = verify_signature(commit)
    except SigningUnavailable:
        return "unverifiable"
    return "verified" if ok else "invalid"


def show_data(repo_root: Path, rev: str) -> dict:
    """The payload of `av show`; also what `Repo.show()` returns."""
    from av_engine import refs
    from av_engine.handoff import _commit_parent, load_commit
    from av_engine.semdiff import diff_trees, human_summary

    tag = None
    try:
        tag = refs.read_tag(repo_root, rev)
    except refs.TagError:
        pass
    commit_hash, commit = commit_of(repo_root, rev)
    parent = _commit_parent(commit)
    parent_tree = (load_commit(repo_root, parent) or {}).get("tree", {}) if parent else {}
    sd = diff_trees(parent_tree, commit.get("tree", {}))
    files = {kind: sorted(e["path"] if isinstance(e, dict) else e for e in entries)
             for kind, entries in sd["files"].items()}
    return {
        "hash": commit_hash, "message": commit.get("message"), "author": commit.get("author"),
        "timestamp": commit.get("timestamp"), "parents": list(commit.get("parents") or []),
        "tags": commit.get("tags") or [], "metrics": commit.get("metrics") or {},
        "run_id": commit.get("run_id"), "env_snapshot_id": commit.get("env_snapshot_id"),
        "signature": signature_status(commit), "files": files, "summary": human_summary(sd),
        "tag": ({"name": rev, "annotated": bool(tag.get("annotated")), "tagger": (tag.get("tag") or {}).get("tagger"),
                 "time": (tag.get("tag") or {}).get("time"), "message": (tag.get("tag") or {}).get("message")} if tag else None),
    }


def show(request: contracts.Rev, context) -> dict:
    return show_data(repository(context), request.rev)


def reflog(request: contracts.Reflog, context) -> dict:
    from av_engine import refs

    ref = request.ref
    name = ref if ref == "HEAD" or ref.startswith("refs/") else f"refs/heads/{ref}"
    return {"ref": name, "entries": refs.read_reflog(repository(context), name, request.limit)}


def _ignored_files(repo_root: Path) -> list[str]:
    """Files under the repo the ignore rules (or default ignored dirs) exclude from tracking."""
    visible = {p.relative_to(repo_root).as_posix() for p in iter_working_files(repo_root, repo_root=repo_root)}
    hidden = []
    for dirpath, dirnames, names in os.walk(repo_root):
        dirnames[:] = [d for d in dirnames if d not in (".av", ".git")]
        for name in names:
            rel = (Path(dirpath) / name).relative_to(repo_root).as_posix()
            if rel not in visible and not name.endswith((".pyc", ".av-pointer")):
                hidden.append(rel)
    return hidden


def list_files(request: contracts.ListFiles, context) -> dict:
    """The tracked files, or those in one state (the same classification as `av status`)."""
    root = repository(context)
    idx = Index(root)
    states = dict(zip(("staged", "modified", "deleted", "others"), compute_status(root, idx)))
    if request.only == "ignored":
        files = _ignored_files(root)
    else:
        files = states[request.only] if request.only else list(idx.get_all_entries())
    return {"files": sorted(files)}


def list_tree(request: contracts.ListTree, context) -> dict:
    commit_hash, commit = commit_of(repository(context), request.rev)
    prefix = request.path.strip("/")
    rows = []
    seen_dirs: set[str] = set()
    for p, e in sorted(commit.get("tree", {}).items()):
        if prefix and not (p == prefix or p.startswith(prefix + "/")):
            continue
        rest = p[len(prefix) + 1:] if prefix and p != prefix else p
        if not request.recursive and "/" in rest and p != prefix:
            top = (prefix + "/" if prefix else "") + rest.split("/", 1)[0]
            if top not in seen_dirs:
                seen_dirs.add(top)
                rows.append({"path": top, "type": "tree", "size": None, "hash": None})
            continue
        rows.append({"path": p, "type": e.get("type"), "size": e.get("size"), "hash": e.get("hash")})
    return {"commit": commit_hash, "files": rows}
