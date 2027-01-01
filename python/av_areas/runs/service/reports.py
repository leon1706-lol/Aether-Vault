"""Reports about runs, commits and files: side-by-side metrics, model and data cards, the inside of a data file, unit
checks and the numbers of the repository."""
from __future__ import annotations

import fnmatch
import json
import os
import shutil
import tempfile
from pathlib import Path

from av_core.errors import AVError
from av_engine import hints as tips
from av_engine.objects import read_committed_to_temp
from av_engine.refs import resolve_commit
from av_engine.treecommit import commit_scoped_paths

from .. import contracts
from .cards import build_card
from .runtable import build_table, run_metrics
from .savings import measure


def _repo(context) -> Path:
    """The repository of the call. A frame that looks for one only when it is needed gives `context.extra["repo"]`."""
    root = context.root or context.extra.get("repo", lambda: None)()
    if root is None:
        raise AVError("not_a_repo", "Not an Aether-Vault repository. Run 'av init' first.")
    return root


def _only(metrics: str | None) -> list[str] | None:
    return [m.strip() for m in metrics.split(",") if m.strip()] if metrics else None


def _commit(repo_root, ref: str) -> dict:
    commit = resolve_commit(repo_root, ref)
    if commit is None:
        raise AVError("validation", f"unknown ref or commit: {ref}")
    return commit


def compare_runs(request: contracts.CompareRuns, context) -> dict:
    columns = []
    for run_id in request.run_ids:
        metrics, source = run_metrics(context.root, run_id)
        if not metrics:
            raise AVError("validation", f"no metrics found for run {run_id} (local commits, sweeps, registry)")
        columns.append({"label": run_id[:8], "metrics": metrics, "source": source})
    return build_table(columns, _only(request.metrics))


def compare_commits(request: contracts.CompareCommits, context) -> dict:
    columns = []
    for ref in request.refs:
        commit = _commit(context.root, ref)
        label = f"{ref} ({str(commit.get('hash') or commit.get('id') or '')[:7]})".replace(" ()", "")
        columns.append({"label": label, "metrics": commit.get("metrics") or {}, "source": "commit"})
    return build_table(columns, _only(request.metrics))


def card(request: contracts.MakeCard, context) -> dict:
    """The card of a commit; with `out` it is written there, with `commit` it is also committed."""
    repo_root = context.root
    if request.kind not in ("model", "data"):
        raise AVError("validation", "kind must be 'model' or 'data'")
    commit = _commit(repo_root, request.ref)
    markdown, data = build_card(repo_root, request.kind, commit, inspect=request.inspect,
                                max_inspect_mb=request.max_inspect_mb)
    out = request.out or (f"{request.kind.upper()}_CARD.md" if request.commit else None)
    committed = None
    if out:
        target = Path(out)
        if not target.is_absolute():
            target = repo_root / target
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(markdown, encoding="utf-8", newline="\n")
        data["path"] = str(target)
        if request.commit:
            try:
                rel = str(target.resolve().relative_to(repo_root.resolve())).replace(os.sep, "/")
            except ValueError:
                raise AVError("validation", "--commit needs --out inside the repository") from None
            committed = commit_scoped_paths(repo_root, [rel], f"{request.kind} card for {str(commit['hash'])[:12]}",
                                            tags=(f"card:{request.kind}",), result_sink=lambda _result: None)
            data["committed"] = committed
    return {**data, "markdown": markdown}


def resolve_target(target: str, context) -> tuple[str, str | None, str | None]:
    """(path to read, commit hash or None, temp dir to delete or None) for `target`: a file, or `REF:path` naming a
    committed file, reassembled into a temp dir by the one restore path."""
    if os.path.isfile(target):
        return target, None, None
    ref, sep, rel = target.partition(":")
    if not sep or len(ref) < 2 or not rel:
        raise AVError("validation",
                      f"{target}: no such file (use REF:path for a committed file, e.g. HEAD~1:data/run.npz)")
    repo_root = _repo(context)
    commit = _commit(repo_root, ref)
    rel = rel.replace("\\", "/")
    entry = (commit.get("tree") or {}).get(rel)
    if entry is None:
        raise AVError("validation", f"{rel} is not in commit {commit.get('hash', ref)[:12]}")
    temp = tempfile.mkdtemp(prefix="av-inspect-")
    try:
        path = read_committed_to_temp(repo_root, rel, entry, Path(temp))
    except BaseException:
        shutil.rmtree(temp, ignore_errors=True)
        raise
    return str(path), commit.get("hash"), temp


def inspect(request: contracts.InspectFile, context) -> dict:
    """The arrays of a file or a committed file: shape, dtype, units and statistics, without loading it whole."""
    from av_engine.sci import arrays, formats

    path, commit_hash, temp = resolve_target(request.target, context)
    try:
        try:
            box = formats.open_container(path)
        except formats.SciError as error:
            raise AVError("validation", str(error)) from None
        with box:
            names = [n for n in box.arrays if not request.match or fnmatch.fnmatch(n, request.match)]
            rows = []
            for name in names[:request.max_arrays]:
                row = arrays.describe(box.arrays[name], stats=request.stats)
                if request.units and row["units"]:
                    from av_engine.sci import units as sci_units

                    try:
                        row["dimensionality"] = sci_units.dimensionality(row["units"])
                    except formats.SciError as error:
                        row["dimensionality"] = f"? ({error})"
                rows.append(row)
            return {"path": request.target, "ref": commit_hash, "format": box.format,
                    "size_bytes": os.path.getsize(path), "attrs": box.attrs, "info": box.info,
                    "arrays_total": len(box.arrays), "arrays_matched": len(names), "arrays_shown": len(rows),
                    "elements": sum(a.size for a in box.arrays.values()), "arrays": rows}
    finally:
        if temp:
            shutil.rmtree(temp, ignore_errors=True)


def convert_units(request: contracts.ConvertUnits, context) -> dict:
    from av_engine.sci import formats
    from av_engine.sci import units as sci_units

    try:
        result = sci_units.convert(request.value, request.source, request.target)
        dimension = sci_units.dimensionality(request.target)
    except formats.SciError as error:
        raise AVError("validation", str(error)) from None
    return {"value": request.value, "from": request.source, "to": request.target, "result": result,
            "dimensionality": dimension}


def check_units(request: contracts.CheckUnits, context) -> dict:
    """Each expected metric exists, has a unit (`<key>__unit`), and that unit has the expected dimension."""
    from av_engine.sci import formats
    from av_engine.sci import units as sci_units

    expect: dict[str, str] = {}
    for item in request.expected:
        key, sep, unit = item.partition("=")
        if not sep or not key.strip() or not unit.strip():
            raise AVError("validation", f"--expect '{item}' is not KEY=UNIT")
        expect[key.strip()] = unit.strip()
    if request.file:
        try:
            metrics = json.loads(Path(request.file).read_text(encoding="utf-8"))
        except ValueError as error:
            raise AVError("validation", f"{request.file} is not valid JSON: {error}") from None
        if not isinstance(metrics, dict):
            raise AVError("validation", f"{request.file} must hold a JSON object")
        source = request.file
    else:
        commit = _commit(_repo(context), request.ref or "HEAD")
        metrics = commit.get("metrics") or {}
        source = str(commit.get("hash", ""))[:12]
    try:
        rows = sci_units.check_metrics(metrics, expect)
    except formats.SciError as error:
        raise AVError("validation", str(error)) from None
    bad = [r for r in rows if r["status"] in ("incompatible", "no_unit", "no_metric")]
    data = {"source": source, "rows": rows, "ok": not bad}
    if bad:
        raise AVError("validation", "; ".join(f"{r['key']}: {r['status']}" for r in bad), data)
    return data


def statistics(request: contracts.Statistics, context) -> dict:
    if request.hints:
        tips.set_enabled(request.hints == "on")
        return {"hints": request.hints}
    return measure(_repo(context))
