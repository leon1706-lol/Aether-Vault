"""Tag sync with a registry: a queue (`.av/pending_tags`) so an offline `av tag` is never
lost, a flush that pushes what the registry can take, and a fetch that receives remote tags.

Tags are refs named `<project_id>/tags/<name>` with kind "tag" on the registry. A tag whose
commit is itself still queued for push waits in the queue: the registry would refuse a ref
to a commit it does not have yet.
"""
from __future__ import annotations

import json
from pathlib import Path

from av_engine import refs as _refs

ORIGIN = "origin"


def _path(repo_root: Path) -> Path:
    return repo_root / ".av" / "pending_tags"


def load_pending_tags(repo_root: Path) -> list[dict]:
    path = _path(repo_root)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            raise ValueError("expected a list")
    except (OSError, ValueError) as exc:
        from av_engine.exceptions import CorruptStateError

        raise CorruptStateError(f"{path} can't be read ({exc}); left as it is.") from exc
    return data


def _save(repo_root: Path, entries: list[dict]) -> None:
    from av_engine.fsutil import atomic_write_json_compact

    path = _path(repo_root)
    if not entries:
        path.unlink(missing_ok=True)
        return
    atomic_write_json_compact(path, entries)


def _remote_of(entry: dict) -> str:
    return entry.get("remote") or ORIGIN


def queue_tag(repo_root: Path, name: str, target: str | None, *, force: bool = False,
              delete: bool = False, remote: str = ORIGIN) -> None:
    """Queues a tag push (or delete), replacing an older entry for the same tag and remote."""
    from av_engine.fsutil import RepoLock

    with RepoLock(repo_root, "queue.lock"):
        entries = [e for e in load_pending_tags(repo_root) if not (e["name"] == name and _remote_of(e) == remote)]
        entry: dict = {"name": name, "target": target}
        if force:
            entry["force"] = True
        if delete:
            entry["delete"] = True
        if remote != ORIGIN:
            entry["remote"] = remote
        entries.append(entry)
        _save(repo_root, entries)


def tag_meta(repo_root: Path, name: str) -> dict | None:
    """The annotation a registry stores for tag `name`, or None for a lightweight tag."""
    info = _refs.read_tag(repo_root, name)
    if not info or not info["tag"]:
        return None
    return {k: v for k, v in info["tag"].items() if k in ("tagger", "time", "message", "signature")}


def flush_pending_tags(repo_root: Path, client, cfg: dict, remote: str = ORIGIN) -> dict:
    """Pushes queued tags of `remote`. Returns {"pushed", "queued", "conflicts"}; a
    registry that cannot be reached leaves everything queued."""
    from av_engine.pending import load_pending_push
    from av_engine.client import AuthenticationError

    entries = load_pending_tags(repo_root)
    mine = [e for e in entries if _remote_of(e) == remote]
    result = {"pushed": 0, "queued": len(mine), "conflicts": []}
    if not mine or not client.server_available():
        return result
    waiting = {e["commit_hash"] for e in load_pending_push(repo_root)
               if (e.get("remote") or ORIGIN) == remote}
    project = cfg["project_id"]
    done: list[dict] = []
    for entry in mine:
        ref = f"{project}/tags/{entry['name']}"
        try:
            if entry.get("delete"):
                outcome = client.delete_tag(ref)
            elif entry.get("target") in waiting:
                continue
            else:
                outcome = client.put_tag(ref, entry["target"], tag_meta(repo_root, entry["name"]),
                                         bool(entry.get("force")))
        except AuthenticationError as exc:
            if getattr(exc, "av_code", None):  # plan, policy, lock: the caller says why
                raise
            break  # a rejected token: stays queued, like an unreachable registry
        if outcome in ("ok", "gone"):
            done.append(entry)
            result["pushed"] += 1
        elif outcome == "exists":
            done.append(entry)  # cannot succeed without force: report it, do not retry forever
            result["conflicts"].append(entry["name"])
        elif outcome == "unreachable":
            break
    if done:
        from av_engine.fsutil import RepoLock

        with RepoLock(repo_root, "queue.lock"):
            keys = {(e["name"], _remote_of(e)) for e in done}
            _save(repo_root, [e for e in load_pending_tags(repo_root) if (e["name"], _remote_of(e)) not in keys])
    result["queued"] = len([e for e in load_pending_tags(repo_root) if _remote_of(e) == remote])
    return result


def fetch_tags(repo_root: Path, client, cfg: dict) -> dict:
    """Receives the registry's tags. A local tag of the same name at another commit is
    kept (tags are immutable) and reported; a tag on a commit this repo lacks is skipped."""
    project = cfg["project_id"]
    prefix = f"{project}/tags/"
    result: dict = {"received": [], "conflicts": [], "missing_commit": []}
    remote_tags = {k[len(prefix):]: v for k, v in client.list_tags(project).items() if k.startswith(prefix)}
    for name, target in sorted(remote_tags.items()):
        local = _refs.read_tag(repo_root, name)
        if local:
            if local["target"] != target:
                result["conflicts"].append(name)
            continue
        if not (repo_root / ".av" / "commits" / f"{target}.json").is_file():
            result["missing_commit"].append(name)
            continue
        meta = (client.get_ref_full(prefix + name) or {}).get("meta") or {}
        body = None
        if meta:
            body = {"name": name, "target": target, **{k: v for k, v in meta.items() if k in ("tagger", "time", "message", "signature")}}
        try:
            _refs.write_tag(repo_root, name, target, body=body)
        except _refs.TagError:
            continue
        result["received"].append(name)
    return result


class TagProtected(_refs.TagError):
    """Moving the tag is forbidden by a `tag:<glob>` policy with `protect_tag`."""

    reason = "policy_denied"


def protected_pattern(repo_root: Path, name: str) -> str | None:
    """The `tag:` policy glob that forbids moving `name`, if any."""
    import fnmatch

    from av_engine.policies import load_policies

    for key, entry in load_policies(repo_root).items():
        if key.startswith("tag:") and entry.get("protect_tag") and fnmatch.fnmatch(name, key[4:]):
            return key[4:]
    return None


def flush_for(repo_root: Path, remote: str = ORIGIN, client=None) -> dict:
    """Pushes the queued tags for `remote` (offline: they stay queued)."""
    from av_engine.client import VaultClient
    from av_engine.repo import load_config, resolve_remote

    cfg = load_config(repo_root)
    client = client or VaultClient(*resolve_remote(repo_root, cfg, remote=None if remote == ORIGIN else remote))
    return flush_pending_tags(repo_root, client, cfg, remote)


def create_tag(repo_root: Path, name: str, rev: str = "HEAD", message: str | None = None,
               force: bool = False, client=None) -> dict:
    """THE tag-creation path (`av tag`, `Repo.tag`): resolve, policy-check, write (signed when
    annotated and a key exists), queue, and push if the registry answers."""
    import datetime as _dt
    import os

    from av_engine.materialize import resolve_rev

    target = resolve_rev(repo_root, rev)
    if _refs.read_tag(repo_root, name) and force:
        pattern = protected_pattern(repo_root, name)
        if pattern:
            raise TagProtected(f"tag '{name}' is protected by policy 'tag:{pattern}': it cannot be moved")
    body = None
    if message is not None:
        body = {"name": name, "target": target, "tagger": os.environ.get("AV_AUTHOR", "anonymous"),
                "time": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"), "message": message}
        try:
            from av_core.signing import sign_payload

            signature = sign_payload(body, repo_root)
        except Exception:
            signature = None
        if signature:
            body["signature"] = signature
    result = _refs.write_tag(repo_root, name, target, body=body, force=force)
    queue_tag(repo_root, name, target, force=force)
    flushed = flush_for(repo_root, client=client)
    return {"created": name, "target": target, "annotated": result["annotated"], "moved": result["moved"],
            "previous": result["previous"], "queued": flushed["queued"] > 0, "pushed": flushed["pushed"] > 0}


def delete_tag(repo_root: Path, name: str, client=None) -> dict:
    target = _refs.delete_tag(repo_root, name)
    queue_tag(repo_root, name, None, delete=True)
    flushed = flush_for(repo_root, client=client)
    return {"deleted": name, "target": target, "queued": flushed["queued"] > 0}


def list_tags(repo_root: Path, pattern: str = "*") -> list[dict]:
    import fnmatch

    rows = []
    for name in _refs.tag_names(repo_root):
        if not fnmatch.fnmatch(name, pattern):
            continue
        info = _refs.read_tag(repo_root, name)
        message = ((info["tag"] or {}).get("message") or "").splitlines()[:1]
        rows.append({"name": name, "target": info["target"], "annotated": info["annotated"],
                     "message": message[0] if message else None})
    return rows
