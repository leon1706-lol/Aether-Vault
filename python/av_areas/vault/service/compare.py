"""Comparing two commits, the index or the working tree: renames, stored bytes, chunk and layer reuse, changed
tensors, and with `content` the numbers inside array files and the cells of notebooks."""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from av_core.errors import AVError
from av_engine.artifactdiff import compare_commits, compare_staged, compare_working
from av_engine.callsite import repository
from av_engine.objects import read_committed_to_temp

from .. import contracts


def _content_diff(repo_root, path: str, old_entry: dict, new_entry: dict, temp: Path, *, rtol: float, atol: float,
                  device: str, max_arrays: int) -> dict | None:
    """Array-by-array numeric comparison of one changed file across two commits (None when the
    format has no reader). New is compared against old, so relative errors are relative to old."""
    from av_engine.sci import arrays, formats

    kind = formats.detect(path)
    if kind is None or kind == "notebook":
        return None
    old_path = read_committed_to_temp(repo_root, path, old_entry, temp / "old")
    new_path = read_committed_to_temp(repo_root, path, new_entry, temp / "new")
    try:
        with formats.open_container(old_path, kind) as old, formats.open_container(new_path, kind) as new:
            added = sorted(set(new.arrays) - set(old.arrays))
            removed = sorted(set(old.arrays) - set(new.arrays))
            rows, unchanged, skipped = [], 0, 0
            for name in sorted(set(old.arrays) & set(new.arrays)):
                a, b = new.arrays[name], old.arrays[name]
                if not (a.readable and b.readable):
                    skipped += 1
                    continue
                result = arrays.compare(a, b, rtol=rtol, atol=atol, device=device)
                if result["same_shape"] and result["frac_changed"] == 0 and not result["nan_mismatch"]:
                    unchanged += 1
                else:
                    rows.append({"name": name, **result})
    except formats.SciError as error:
        return {"path": path, "format": kind, "error": str(error)}
    rows.sort(key=lambda r: (r["rel_l2"] is None, -(r["rel_l2"] or 0.0)))
    return {"path": path, "format": kind, "arrays_added": added[:max_arrays], "arrays_removed": removed[:max_arrays],
            "arrays_unchanged": unchanged, "arrays_unreadable": skipped, "arrays_changed": len(rows),
            "arrays": rows[:max_arrays]}


def _notebook_diff(repo_root, path: str, old_entry: dict, new_entry: dict, temp: Path) -> dict:
    from av_engine.sci import formats, notebook

    old_path = read_committed_to_temp(repo_root, path, old_entry, temp / "old")
    new_path = read_committed_to_temp(repo_root, path, new_entry, temp / "new")
    try:
        return {"path": path, **notebook.diff_cells(notebook.read_cells(str(old_path)), notebook.read_cells(str(new_path)))}
    except formats.SciError as error:
        return {"path": path, "error": str(error)}


def _numbers(root: Path, request: contracts.Diff, sd: dict) -> None:
    """Adds "notebooks" and, when asked for, "content": both need the two versions of each changed file."""
    from av_engine.handoff import load_commit

    # A staged comparison has no target commit; it only needs the trees for notebook cells, which it skips.
    old_tree = ((load_commit(root, sd["base"]) if sd["base"] else None) or {}).get("tree", {})
    new_tree = ((load_commit(root, sd["target"]) if sd["target"] else None) or {}).get("tree", {})
    changed = [e["path"] for e in sd["files"]["changed"]]
    local = request.staged or request.working
    notebooks = [] if local else [p for p in changed if p.lower().endswith(".ipynb")]
    wanted = [p for p in changed if not p.lower().endswith(".ipynb")] if request.content else []
    if not (notebooks or wanted):
        return
    from av_engine.sci import device as sci_device
    from av_engine.sci import formats

    try:
        run_device = sci_device.resolve(request.device) if wanted else "cpu"
    except formats.SciError as error:
        raise AVError("validation", str(error)) from None
    temp = Path(tempfile.mkdtemp(prefix="av-diff-"))
    try:
        cells = [_notebook_diff(root, p, old_tree[p], new_tree[p], temp) for p in notebooks]
        rows = [r for r in (_content_diff(root, p, old_tree[p], new_tree[p], temp, rtol=request.rtol,
                                          atol=request.atol, device=run_device, max_arrays=request.max_arrays)
                            for p in wanted) if r]
    finally:
        shutil.rmtree(temp, ignore_errors=True)
    if cells:
        sd["notebooks"] = cells
    if request.content:
        sd["content"] = rows


def compare(request: contracts.Diff, context) -> dict:
    root = repository(context)
    paths = request.paths
    try:
        if request.staged or request.working:
            sd = (compare_staged if request.staged else compare_working)(root, paths)
        else:
            sd = compare_commits(root, request.old, request.new, paths)
    except ValueError as exc:
        raise AVError("validation", str(exc)) from None
    _numbers(root, request, sd)
    return sd
