"""The `.av/` repository format: its version stamp, forward protection, and what each entry is (spec 5 / 9.A).
Both editions share one format; an entry av does not know is left alone. Stdlib only."""
from __future__ import annotations

from pathlib import Path

REPO_FORMAT = 1
MAX_READABLE_FORMAT = 1
# The newest `min_client` this code satisfies. Not the package version: a dev build sorts before the release it is.
CLIENT_LEVEL = (1, 14, 0)

# Commands that only read: they keep working, with a warning, on a repository made by a newer av.
READ_ONLY_COMMANDS = frozenset("""
    capabilities diff doctor edition fsck list-meta log ls-files ls-tree reflog show stats status upgrade
""".split())

# .av entry -> (feature, edition that writes it)
ENTRIES = {
    "HEAD": ("Current branch", "lite"),
    "refs": ("Branches", "lite"),
    "objects": ("Content-addressed objects", "lite"),
    "commits": ("Commits and their metrics", "lite"),
    "index": ("Staging index", "lite"),
    "config": ("Repository configuration and remotes", "lite"),
    "tags": ("Tags", "lite"),
    "registry.json": ("Tag and metric registry", "lite"),
    "stash": ("Stashes", "lite"),
    "logs": ("Reflog", "lite"),
    "pending_push": ("Offline push queue", "lite"),
    "pending_tags": ("Offline tag queue", "lite"),
    "journal": ("Commit journal", "lite"),
    "last_conflict.json": ("Merge conflict state", "lite"),
    "merge_state.json": ("Merge in progress", "lite"),
    "keys": ("Commit signing keys", "lite"),
    "trusted_keys": ("Trusted signing keys", "lite"),
    "repl_history": ("Interactive session history", "lite"),
    "lock": ("Writer lock", "lite"),
    "queue.lock": ("Push queue lock", "lite"),
    "actions.jsonl": ("Agent action log", "lite"),
    "attestations.log": ("Attestations", "main"),
    "branch_policy.json": ("Branch policies", "main"),
    "policies.json": ("Promotion policies", "main"),
    "canaries.json": ("Canaries", "main"),
    "context": ("Context notes", "main"),
    "env_snapshot.json": ("Environment snapshot", "main"),
    "improver": ("Improver state", "main"),
    "improver_policy.json": ("Improver policy", "main"),
    "repro": ("Reproducibility captures", "main"),
    "replay-venv": ("Replay environments", "main"),
    "run.json": ("Active run", "main"),
    "sandbox": ("Sandbox jobs", "main"),
    "sweeps": ("Sweeps", "main"),
    "tool_manifests": ("Tool manifests", "main"),
}


def _version_tuple(text: str) -> tuple[int, ...]:
    parts = []
    for part in str(text).split(".")[:3]:
        digits = "".join(c for c in part if c.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts + [0] * (3 - len(parts)))


def problem(config: dict) -> str | None:
    """Why this av must not write to a repository with this config, or None."""
    version = config.get("format", 1)
    if not isinstance(version, int) or version > MAX_READABLE_FORMAT:
        return f"This repository uses format {version}; this av reads up to format {MAX_READABLE_FORMAT}. Update av."
    minimum = config.get("min_client")
    if minimum and _version_tuple(minimum) > CLIENT_LEVEL:
        return f"This repository needs av {minimum} or newer. Update av."
    return None


def features(repo_root: Path) -> list[dict]:
    """What is present under `.av/` (plus `handoff.avh`), and which edition writes it."""
    found = []
    av_dir = repo_root / ".av"
    for path in sorted(av_dir.iterdir()) if av_dir.is_dir() else []:
        name, edition = ENTRIES.get(path.name, ("Unknown data (kept as it is)", "unknown"))
        if path.is_dir() and not any(path.iterdir()):
            continue
        found.append({"name": name, "edition": edition, "where": f".av/{path.name}"})
    if (repo_root / "handoff.avh").is_file():
        found.append({"name": "Handoff document", "edition": "main", "where": "handoff.avh"})
    return found
