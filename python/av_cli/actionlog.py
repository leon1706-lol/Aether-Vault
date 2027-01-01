"""Append-only agent action log (v1.3.1). `.av/actions.jsonl` records one line per logged
decision, content-addressed via `casobj` so it can be referenced from a commit/run and
replayed with `av replay-actions`.
"""
from __future__ import annotations

import datetime
import json
import os
from pathlib import Path

#: Command groups whose mutating verbs are agent decisions worth replaying, plus the top-level verbs that are one.
AGENT_GROUPS = frozenset({
    "improver", "canary", "freeze", "incident", "eval", "task", "plan", "budget", "scheduler", "review",
    "critique", "lineage", "blackboard", "sandbox", "strategy", "lessons", "tools", "policy", "run", "context",
})
AGENT_VERBS = frozenset({"promote", "revert", "reset", "stash", "merge", "incident"})
#: Leaves that only read. Anything else under an agent group is recorded.
READ_LEAVES = frozenset({
    "show", "list", "status", "search", "current", "queue", "logs", "export", "validate", "verify", "get",
    "lineage", "log", "diff", "dlq",
})
_SECRET_FLAG = ("token", "password", "secret", "key")


def is_mutating(words: list[str]) -> bool:
    """True for an agent decision: `av improver register` / `Repo.improver_register` -> ["improver", "register"].
    Bare verbs (`promote`) qualify; a group's read-only leaves do not."""
    if not words:
        return False
    if len(words) == 1:
        return words[0] in AGENT_VERBS
    return words[0] in AGENT_GROUPS and words[-1] not in READ_LEAVES


def redact_args(args: list[str]) -> list[str]:
    """Drops values of secret-looking options so the log can be published."""
    out, hide = [], False
    for arg in args:
        if hide:
            out.append("***")
            hide = False
        elif arg.startswith("--") and any(w in arg.lower() for w in _SECRET_FLAG):
            if "=" in arg:
                out.append(arg.split("=", 1)[0] + "=***")
            else:
                out.append(arg)
                hide = True
        else:
            out.append(arg)
    return out


def record(repo_root: Path | None, words: list[str], surface: str, exit_code: int = 0, args: list[str] | None = None) -> None:
    """Best-effort record of one agent decision; never raises (a log must not fail the action it describes).
    `command` stays empty, so `av replay-actions --execute` never re-runs a recorded mutation."""
    if repo_root is None or os.environ.get("AV_ACTION_LOG") == "0":
        return
    try:
        log_action(repo_root, " ".join(words), {"surface": surface, "exit_code": exit_code,
                                                "args": redact_args(list(args or []))})
    except OSError:
        pass


def _log_path(repo_root: Path) -> Path:
    return repo_root / ".av" / "actions.jsonl"


def log_action(repo_root: Path, action: str, details: dict | None = None,
              actor: str | None = None, command: list[str] | None = None) -> dict:
    """Appends one entry. `command`, when given, is what `av replay-actions --execute`
    re-runs to check reproducibility."""
    entry = {
        "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "actor": actor or os.environ.get("AV_AUTHOR", "anonymous"),
        "action": action,
        "details": details or {},
        "command": command,
    }
    path = _log_path(repo_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")
    return entry


def read_actions(repo_root: Path) -> list[dict]:
    path = _log_path(repo_root)
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue  # tolerate a corrupt/partial trailing line, same as context/memory.jsonl
    return out


def publish_action_log(repo_root: Path, client, project_id: str, run_id: str | None = None) -> str | None:
    """Content-addresses the current action log and uploads it, returning the object id
    (or None if the log is empty). Never raises — this is a nice-to-have record, not a gate."""
    from av_engine import casobj

    actions = read_actions(repo_root)
    if not actions:
        return None
    doc = {"kind": "action_log", "actions": actions}
    object_id = casobj.write_object(repo_root, doc)
    if not client.upload_object(casobj.object_path(repo_root, object_id), object_id):
        return None
    resp = client.session.post(f"{client.server_url}/api/action-logs", json={
        "project_id": project_id, "run_id": run_id, "object_id": object_id,
    })
    return object_id if resp.status_code in (200, 201) else None
