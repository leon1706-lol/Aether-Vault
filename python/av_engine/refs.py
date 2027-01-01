"""Refs, the reflog, tags, and revision resolution -- the one place `.av/refs`, `.av/HEAD`
and `.av/logs` are written.

Every ref move goes through `write_ref`/`set_head`, so the reflog records it and `av reset`
can never lose work. Tags are immutable refs under `.av/refs/tags/<name>`; an annotated tag
adds an object `.av/tags/<hash>.json` (tagger, time, message, target, optional signature).
"""
from __future__ import annotations

from av_engine import journal

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from av_engine.exceptions import ReportedValidationError
from av_core.refnames import validate_ref_name
from av_engine.revparse import is_hex_prefix, parse_rev, pick_prefix, walk

HEADS = "refs/heads"
TAGS = "refs/tags"


class RevisionError(ReportedValidationError):
    """A revision that names nothing, or names several things."""

    reason = "unknown_revision"

    def __init__(self, message: str, *, reason: str = "unknown_revision", candidates: list[str] | None = None):
        super().__init__(message)
        self.reason = reason
        self.candidates = candidates or []


class TagError(ReportedValidationError):
    reason = "tag_error"

    def __init__(self, message: str, *, reason: str = "tag_error"):
        super().__init__(message)
        self.reason = reason


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


# ---------------------------------------------------------------------------
# HEAD and branches
# ---------------------------------------------------------------------------

def head_state(repo_root: Path) -> tuple[str | None, str | None]:
    """(branch name or None when detached, commit hash or None)."""
    content = _read(repo_root / ".av" / "HEAD")
    if content.startswith("ref: "):
        ref = content[5:].strip()
        branch = ref[len(HEADS) + 1:] if ref.startswith(HEADS + "/") else None
        return branch, _read(repo_root / ".av" / ref) or None
    return None, content or None


def branch_tip(repo_root: Path, name: str) -> str | None:
    return _read(repo_root / ".av" / HEADS / name) or None


def list_branches(repo_root: Path) -> dict[str, str]:
    base = repo_root / ".av" / HEADS
    if not base.is_dir():
        return {}
    return {p.relative_to(base).as_posix(): _read(p) for p in sorted(base.rglob("*")) if p.is_file()}


# ---------------------------------------------------------------------------
# reflog
# ---------------------------------------------------------------------------

def _log_path(repo_root: Path, ref: str) -> Path:
    return repo_root / ".av" / "logs" / ref


def append_reflog(repo_root: Path, ref: str, old: str | None, new: str, action: str) -> None:
    """One JSON line per move of `ref` ("HEAD" or "refs/heads/<b>")."""
    path = _log_path(repo_root, ref)
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {"old": old or "", "new": new, "action": action, "time": _now()}
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(entry, separators=(",", ":")) + "\n")


def read_reflog(repo_root: Path, ref: str = "HEAD", limit: int | None = None) -> list[dict]:
    """Entries newest first."""
    path = _log_path(repo_root, ref)
    entries: list[dict] = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                entries.append(json.loads(line))
            except ValueError:
                continue
    entries.reverse()
    return entries[:limit] if limit else entries


def write_ref(repo_root: Path, ref: str, new: str, action: str) -> None:
    """Atomically points `ref` (e.g. "refs/heads/main") at `new` and logs the move, on the
    ref's own log and on HEAD's when HEAD follows it."""
    from av_engine.fsutil import atomic_write_text

    journal.checkpoint(repo_root)
    path = repo_root / ".av" / ref
    old = _read(path) or None
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, new)
    if old == new:
        return
    append_reflog(repo_root, ref, old, new, action)
    if _read(repo_root / ".av" / "HEAD") == f"ref: {ref}":
        append_reflog(repo_root, "HEAD", old, new, action)


def set_head(repo_root: Path, content: str, action: str) -> None:
    """Writes `.av/HEAD` (`ref: refs/heads/b` or a bare hash) and logs a HEAD move when the
    commit it resolves to changed."""
    from av_engine.fsutil import atomic_write_text

    journal.checkpoint(repo_root)

    _, old = head_state(repo_root)
    atomic_write_text(repo_root / ".av" / "HEAD", content.rstrip("\n") + "\n")
    _, new = head_state(repo_root)
    if new and new != old:
        append_reflog(repo_root, "HEAD", old, new, action)


# ---------------------------------------------------------------------------
# commits
# ---------------------------------------------------------------------------

def commit_parents(commit: dict | None) -> list[str]:
    """Parents of a commit dict, in either the local (`parents`) or registry shape."""
    if not commit:
        return []
    parents = commit.get("parents")
    if isinstance(parents, list):
        return [p for p in parents if p]
    parent = commit.get("parent_hash")
    return [parent] if parent else []


def _load(repo_root: Path, commit_hash: str) -> dict | None:
    from av_engine.handoff import load_commit

    return load_commit(repo_root, commit_hash)


def all_commit_hashes(repo_root: Path) -> list[str]:
    folder = repo_root / ".av" / "commits"
    return sorted(p.stem for p in folder.glob("*.json")) if folder.is_dir() else []


# ---------------------------------------------------------------------------
# tags
# ---------------------------------------------------------------------------

def tag_names(repo_root: Path) -> list[str]:
    base = repo_root / ".av" / TAGS
    if not base.is_dir():
        return []
    return sorted(p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file())


def read_tag(repo_root: Path, name: str) -> dict | None:
    """{"name", "target", "annotated": bool, "object": hash|None, "tag": object dict|None}."""
    path = repo_root / ".av" / TAGS / name
    if not path.is_file():
        return None
    lines = _read(path).splitlines()
    target = lines[0].strip() if lines else ""
    obj = next((l.split(":", 1)[1].strip() for l in lines[1:] if l.startswith("object:")), None)
    body = None
    if obj:
        body_path = repo_root / ".av" / "tags" / f"{obj}.json"
        try:
            body = json.loads(body_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            body = None
    return {"name": name, "target": target, "annotated": bool(obj), "object": obj, "tag": body}


def tag_object_hash(body: dict) -> str:
    """Content hash of an annotated tag's canonical bytes (signature excluded)."""
    payload = {k: v for k, v in body.items() if k != "signature"}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def write_tag(repo_root: Path, name: str, target: str, *, body: dict | None = None, force: bool = False) -> dict:
    """Creates tag `name` at commit `target` (immutable: an existing tag needs `force`)."""
    from av_engine.fsutil import atomic_write_json, atomic_write_text

    validate_name = validate_ref_name
    try:
        validate_name(name)
    except ValueError as exc:
        raise TagError(str(exc), reason="invalid_tag_name") from exc
    existing = read_tag(repo_root, name)
    if existing and not force:
        raise TagError(f"tag '{name}' already exists at {existing['target'][:7]}: use --force to move it",
                       reason="tag_exists")
    text = target
    obj = None
    if body is not None:
        obj = tag_object_hash(body)
        atomic_write_json(repo_root / ".av" / "tags" / f"{obj}.json", body)
        text = f"{target}\nobject: {obj}"
    path = repo_root / ".av" / TAGS / name
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, text)
    return {"name": name, "target": target, "annotated": obj is not None, "object": obj,
            "moved": bool(existing), "previous": existing["target"] if existing else None}


def delete_tag(repo_root: Path, name: str) -> str:
    path = repo_root / ".av" / TAGS / name
    existing = read_tag(repo_root, name)
    if not existing:
        raise TagError(f"no tag named '{name}'", reason="unknown_tag")
    path.unlink()
    base = repo_root / ".av" / TAGS
    for parent in path.parents:  # drop emptied `release/` style folders
        if parent == base or any(parent.iterdir()):
            break
        parent.rmdir()
    return existing["target"]


# ---------------------------------------------------------------------------
# resolution
# ---------------------------------------------------------------------------

def resolve_rev(repo_root: Path, rev: str) -> str:
    """The full commit hash `rev` names. Accepts `HEAD`/`@`, a branch, a tag, a full or
    short hash, each followed by `~N`, `^`, `^N`. Raises RevisionError (exit 15) when it
    names nothing, or names several commits (the candidates are on the error)."""
    try:
        base, ops = parse_rev(rev)
    except ValueError as exc:
        raise RevisionError(str(exc)) from exc
    start = _resolve_base(repo_root, base)
    found = walk(start, ops, lambda h: commit_parents(_load(repo_root, h)))
    if found is None:
        raise RevisionError(f"'{rev}' goes past the start of history", reason="unknown_revision")
    return found


def _resolve_base(repo_root: Path, base: str) -> str:
    if base in ("HEAD", "@"):
        _, tip = head_state(repo_root)
        if not tip:
            raise RevisionError("HEAD has no commits yet")
        return tip
    branch, tag = branch_tip(repo_root, base), read_tag(repo_root, base)
    if branch and tag and branch != tag["target"]:
        raise RevisionError(f"'{base}' is both a branch and a tag", reason="ambiguous_revision",
                            candidates=[f"branch {branch}", f"tag {tag['target']}"])
    if branch or tag:
        return branch or tag["target"]  # type: ignore[index]
    if is_hex_prefix(base):
        chosen, hits = pick_prefix(base, all_commit_hashes(repo_root))
        if chosen:
            return chosen
        if len(hits) > 1:
            raise RevisionError(f"'{base}' is ambiguous: {len(hits)} commits share this prefix",
                                reason="ambiguous_revision", candidates=hits)
    raise RevisionError(f"unknown revision '{base}'")


def resolve_commit(repo_root: Path, ref: str) -> dict | None:
    """The commit `ref` names, or None when it names nothing (or is ambiguous). Read-only
    helper for callers that prefer None to an exception."""
    try:
        return _load(repo_root, resolve_rev(repo_root, ref))
    except RevisionError:
        return None
