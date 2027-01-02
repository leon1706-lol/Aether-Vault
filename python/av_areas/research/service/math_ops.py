"""Mathematics operations: what a Lean project holds, and whether two expressions are the same."""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from av_core.errors import AVError
from av_engine.objects import read_committed_to_temp
from av_engine.refs import resolve_commit
from av_engine.sci.formats import MissingExtra, SciError

from .. import contracts
from . import maths
from .inputs import reading, repository


def committed_inventory(repo_root, directory, ref: str) -> dict:
    """Inventory of DIRECTORY's .lean files as they were at REF (reassembled by the one restore path)."""
    commit = resolve_commit(repo_root, ref)
    if commit is None:
        raise AVError("validation", f"unknown ref or commit: {ref}")
    rel_dir = str(directory.resolve().relative_to(repo_root.resolve())).replace(os.sep, "/")
    prefix = "" if rel_dir == "." else rel_dir + "/"
    temp = Path(tempfile.mkdtemp(prefix="av-lean-"))
    try:
        for rel, entry in (commit.get("tree") or {}).items():
            if rel.startswith(prefix) and rel.endswith(".lean"):
                read_committed_to_temp(repo_root, rel, entry, temp / "tree")
        old_root = temp / "tree" / prefix.rstrip("/")
        files = maths.inventory(old_root)["files"] if old_root.is_dir() else []
        return maths._totals({"root": f"{ref}:{prefix}", "files": files})
    finally:
        shutil.rmtree(temp, ignore_errors=True)


def lean(request: contracts.LeanProject, context) -> dict:
    """The inventory and the build of a project. A failed build is part of the answer, not a refusal."""
    root = Path(request.directory).resolve()
    with reading():
        inventory = maths.inventory(root)
    result = {"directory": str(root), "totals": inventory["totals"], "axioms": inventory["axioms"],
              "files": inventory["files"]}
    if request.build is False:
        result["build"] = {"status": "skipped"}
    else:
        with reading():
            result["build"] = maths.lean_build(root, timeout=request.timeout, required=request.build is True)
    result["score"] = maths.lean_score(inventory, result["build"])
    if request.diff_ref:
        repo_root = repository(context)
        try:
            root.relative_to(repo_root.resolve())
        except ValueError:
            raise AVError("validation", "--diff needs the project inside the repository") from None
        old = committed_inventory(repo_root, root, request.diff_ref)
        result["diff"] = maths.diff_inventories(old, inventory)
    return result


def equivalence(request: contracts.Equivalence, context) -> dict:
    if not request.pairs:
        raise AVError("validation", "there are no pairs to check")
    results = []
    for index, pair in enumerate(request.pairs):
        if not isinstance(pair, dict) or "a" not in pair or "b" not in pair:
            raise AVError("validation", f"pair {index} needs 'a' and 'b'")
        try:
            outcome = maths.equivalent(str(pair["a"]), str(pair["b"]), symbols=request.symbols, assume=request.assume,
                                       samples=request.samples, timeout=request.timeout)
        except MissingExtra as error:
            raise AVError("validation", str(error)) from None
        except SciError as error:  # a bad expression is one pair's error, never the whole run's
            outcome = {"equivalent": None, "method": "error", "error": str(error)}
        results.append({"id": pair.get("id", index), **outcome})
    proved = sum(1 for r in results if r["equivalent"] is True)
    return {"score": proved / len(results), "equivalent": proved,
            "different": sum(1 for r in results if r["equivalent"] is False),
            "unknown": sum(1 for r in results if r["equivalent"] is None), "results": results}
