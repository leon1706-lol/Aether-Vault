"""Writes an analysis report into the repo and commits it with metrics, through the one commit seam
(`commit_scoped_paths`). Shared by `av physics --record`, `av quant --record` and friends."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from av_engine.sci.formats import SciError


def record_report(repo_root: Path, report: dict, metrics: dict, report_path: str, message: str, tags: tuple,
                  run_id: str | None = None) -> str | None:
    """Commit `report_path` (written here, stamped with generated_at so a re-run is always a new
    commit) carrying `metrics`. Returns the commit hash. The path must lie inside the repo."""
    from av_engine.treecommit import commit_scoped_paths

    target = Path(report_path)
    if not target.is_absolute():
        target = repo_root / target
    try:
        rel = str(target.resolve().relative_to(repo_root.resolve())).replace(os.sep, "/")
    except ValueError:
        raise SciError("--report must be inside the repository when using --record") from None
    report["generated_at"] = datetime.now(timezone.utc).isoformat()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2, sort_keys=True, default=str), encoding="utf-8", newline="\n")
    return commit_scoped_paths(repo_root, [rel], message, tags=tags, metrics=metrics, run_id=run_id,
                               result_sink=lambda _result: None)
