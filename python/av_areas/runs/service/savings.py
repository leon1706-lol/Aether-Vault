"""What content-addressed storage saved, measured from this repository's own commits."""
from __future__ import annotations

import json
from pathlib import Path


def measure(repo_root: Path) -> dict:
    """`full_copies`: every committed version of every file kept whole. `stored`: each distinct piece once."""
    folder = repo_root / ".av" / "commits"
    full, versions, pieces = 0, 0, {}
    count = 0
    for path in folder.glob("*.json") if folder.exists() else []:
        try:
            tree = json.loads(path.read_text(encoding="utf-8")).get("tree") or {}
        except (OSError, ValueError, AttributeError):
            continue
        count += 1
        for entry in tree.values():
            size = entry.get("size") or 0
            full += size
            versions += 1
            for part in entry.get("layers") or entry.get("chunks") or [entry]:
                pieces[part.get("hash")] = part.get("size") or 0
    stored = sum(pieces.values())
    return {"commits": count, "file_versions": versions, "full_copy_bytes": full, "stored_bytes": stored,
            "saved_bytes": max(full - stored, 0), "saved_percent": round(100 * (full - stored) / full, 1) if full else 0}
