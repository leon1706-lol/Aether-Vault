"""Cell-level view of Jupyter notebooks: what changed in the *source*, ignoring outputs and
execution counts (which differ on every run and bury real edits in a text diff)."""
from __future__ import annotations

import difflib
import json

from .formats import SciError


def read_cells(path: str) -> list[dict]:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            doc = json.load(handle)
    except (OSError, ValueError) as error:
        raise SciError(f"{path}: not a readable notebook ({str(error)[:100]})") from None
    cells = doc.get("cells")
    if cells is None:  # nbformat 3
        cells = [c for ws in doc.get("worksheets", []) for c in ws.get("cells", [])]
    out = []
    for cell in cells:
        source = cell.get("source", cell.get("input", ""))
        out.append({"type": cell.get("cell_type", "code"), "source": "".join(source) if isinstance(source, list) else str(source)})
    return out


def _preview(cell: dict) -> str:
    first = next((line for line in cell["source"].splitlines() if line.strip()), "")
    return first[:80]


def diff_cells(old: list[dict], new: list[dict], limit: int = 50) -> dict:
    """Cells added, removed, changed (same slot, different source) and unchanged, with short previews."""
    key = lambda c: (c["type"], c["source"])
    matcher = difflib.SequenceMatcher(a=[key(c) for c in old], b=[key(c) for c in new], autojunk=False)
    added = removed = changed = unchanged = 0
    details: list[dict] = []

    def note(kind: str, index: int, cell: dict) -> None:
        if len(details) < limit:
            details.append({"kind": kind, "index": index, "type": cell["type"], "preview": _preview(cell)})

    for tag, a0, a1, b0, b1 in matcher.get_opcodes():
        if tag == "equal":
            unchanged += a1 - a0
            continue
        pairs = min(a1 - a0, b1 - b0)
        for i in range(pairs):
            changed += 1
            note("changed", b0 + i, new[b0 + i])
        for i in range(a0 + pairs, a1):
            removed += 1
            note("removed", i, old[i])
        for j in range(b0 + pairs, b1):
            added += 1
            note("added", j, new[j])
    return {"cells_before": len(old), "cells_after": len(new), "added": added, "removed": removed,
            "changed": changed, "unchanged": unchanged, "details": details}
