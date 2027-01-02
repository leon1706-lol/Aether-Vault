"""`av fsck`: recompute what the repository's ids promise. Objects are decoded and hashed with the same routines
restore uses; commit hashes with the one canonicalization the server verifies."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from av_engine import casobj
from av_engine import objstore
from av_core.signing import canonical_commit_bytes


def stored_objects(repo_root: Path):
    """(id, path) of every object file; temp and partial files are not objects."""
    root = repo_root / ".av" / "objects"
    for folder in sorted(root.iterdir()) if root.is_dir() else []:
        for path in sorted(folder.iterdir()) if folder.is_dir() else []:
            if "." not in path.name:
                yield folder.name + path.name, path


def object_is_sound(repo_root: Path, digest: str, path: Path) -> bool:
    try:
        if objstore.hash_object(path) == digest:
            return True
    except (OSError, ValueError):
        return False
    # CAS documents written before signatures became part of the id.
    return casobj.read_object(repo_root, digest) is not None


def tree_entries(tree: dict):
    """(path, object ids) for each entry of a commit tree, flat or the older code/artifacts shape."""
    if "code" in tree or "artifacts" in tree:
        for rel, digest in tree.get("code", {}).items():
            yield rel, [digest]
        tree = tree.get("artifacts", {})
    for rel, entry in tree.items():
        yield rel, objstore._pieces(entry)


def commit_state(path: Path) -> tuple[str, dict | None]:
    """("ok" | "unverifiable" | "corrupt", commit). A commit fetched from a registry without its original payload
    is rebuilt from database columns (it has `root_tree_hash`) and cannot be rehashed."""
    try:
        commit = json.loads(path.read_text(encoding="utf-8"))
        claimed = commit["hash"]
        payload = {k: v for k, v in commit.items() if k not in ("hash", "signature")}
        actual = hashlib.sha256(canonical_commit_bytes(payload)).hexdigest()
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return "corrupt", None
    if claimed != path.stem:
        return "corrupt", commit
    if actual == claimed:
        return "ok", commit
    return ("unverifiable" if "root_tree_hash" in commit else "corrupt"), commit


def ref_targets(repo_root: Path):
    """(name, commit hash) for every branch, tag, ref of a running migration and a detached HEAD."""
    av_dir = repo_root / ".av"
    for kind in ("heads", "tags", "migrations"):
        base = av_dir / "refs" / kind
        for path in sorted(p for p in base.rglob("*") if p.is_file()) if base.is_dir() else []:
            lines = path.read_text(encoding="utf-8").split()
            if lines:
                yield f"refs/{kind}/{path.relative_to(base).as_posix()}", lines[0]
    head = av_dir / "HEAD"
    text = head.read_text(encoding="utf-8").strip() if head.is_file() else ""
    if text and not text.startswith("ref:"):
        yield "HEAD", text


def check(repo_root: Path, *, quick: bool = False, has_remote: bool = False) -> dict:
    corrupt: list[dict] = []
    missing: list[dict] = []
    remote_only: list[dict] = []

    def absent(kind: str, identifier: str, detail: str) -> None:
        (remote_only if has_remote else missing).append({"kind": kind, "id": identifier, "detail": detail})

    present = set()
    for digest, path in stored_objects(repo_root):
        present.add(digest)
        if not quick and not object_is_sound(repo_root, digest, path):
            corrupt.append({"kind": "object", "id": digest, "detail": "content does not match its id"})

    commits: dict[str, dict] = {}
    unverified = 0
    folder = repo_root / ".av" / "commits"
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        state, commit = commit_state(path)
        if state == "corrupt":
            corrupt.append({"kind": "commit", "id": path.stem, "detail": "unreadable or does not match its hash"})
        unverified += state == "unverifiable"
        if commit is not None:
            commits[path.stem] = commit

    reported: set[str] = set()
    for commit_hash, commit in commits.items():
        for parent in commit.get("parents") or []:
            if parent not in commits and parent not in reported:
                reported.add(parent)
                absent("commit", parent, f"parent of {commit_hash[:7]}")
        for rel, ids in tree_entries(commit.get("tree") or {}):
            for digest in ids:
                if digest not in present and digest not in reported:
                    reported.add(digest)
                    absent("object", digest, f"{rel} in {commit_hash[:7]}")

    refs = 0
    for name, target in ref_targets(repo_root):
        refs += 1
        if target not in commits:
            absent("ref", name, f"points at {target[:7]}, which is not here")

    from av_engine import blocklist

    lists = blocklist.check_lists(repo_root, [c.get("tree") or {} for c in commits.values() if "code" not in (c.get("tree") or {})], quick)
    return {"sound": not corrupt and not missing, "quick": quick, "lists": lists,
            "checked": {"objects": len(present), "commits": len(commits), "refs": refs},
            "unverified_commits": unverified, "corrupt": corrupt, "missing": missing, "remote_only": remote_only}
