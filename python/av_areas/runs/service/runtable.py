"""Metric tables for `av compare` (V1.8.0): gather the metrics of runs or commits and lay them
out against the first column."""
from __future__ import annotations

import csv
import io
import json
import math
from pathlib import Path

UNIT_SUFFIX = "__unit"


def commit_metrics_for_run(repo_root: Path, run_id: str) -> dict:
    """Merged metrics of every local commit tagged run:<id>, oldest first so the last value wins."""
    from av_engine.history import collect_all_commits

    tag = f"run:{run_id}"
    merged: dict = {}
    for commit in sorted((c for c in collect_all_commits(repo_root, 5000) if tag in (c.get("tags") or [])),
                         key=lambda c: c.get("timestamp", "")):
        merged.update(commit.get("metrics") or {})
    return merged


def run_metrics(repo_root: Path, run_id: str) -> tuple[dict, str]:
    """(metrics, where they came from) for a run: a sweep trial, local commits, then the registry."""
    from av_areas.runs.service.sweeps import sweeps_dir

    root = sweeps_dir(repo_root)
    if root.is_dir():
        for path in root.glob("*.json"):
            try:
                sweep = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                continue
            for trial in sweep.get("trials", []):
                if trial.get("run_id") == run_id and trial.get("metrics"):
                    return dict(trial["metrics"]), f"sweep {sweep['id']} trial {trial['index']}"
    local = commit_metrics_for_run(repo_root, run_id)
    if local:
        return local, "local commits"
    from av_engine import remote

    try:
        client = remote.registry(repo_root)
        if not getattr(client, "locked", False) and client.server_available():
            body = remote.send(client, "get", f"/api/runs/{run_id}").json()
            if isinstance(body, dict) and body.get("metrics_summary"):
                return dict(body["metrics_summary"]), "registry"
    except Exception:
        pass
    return {}, "none"


def build_table(columns: list[dict], only: list[str] | None = None) -> dict:
    """columns: [{label, metrics}]. Rows are metrics; deltas are against the first column."""
    keys: list[str] = []
    for column in columns:
        for key in column["metrics"]:
            if not key.endswith(UNIT_SUFFIX) and key not in keys:
                keys.append(key)
    if only:
        keys = [k for k in only]
    rows = []
    for key in keys:
        values = [column["metrics"].get(key) for column in columns]
        base = values[0]
        deltas, pcts = [], []
        for value in values:
            number = isinstance(value, (int, float)) and not isinstance(value, bool)
            if number and isinstance(base, (int, float)) and not isinstance(base, bool):
                deltas.append(value - base)
                pcts.append(None if base == 0 else (value - base) / abs(base) * 100.0)
            else:
                deltas.append(None)
                pcts.append(None)
        unit = next((c["metrics"].get(key + UNIT_SUFFIX) for c in columns if key + UNIT_SUFFIX in c["metrics"]), None)
        rows.append({"metric": key, "unit": unit, "values": values, "delta": deltas, "delta_pct": pcts})
    return {"columns": [{"label": c["label"], "source": c.get("source")} for c in columns], "rows": rows}


def _cell(value) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.6g}" if math.isfinite(value) else str(value)
    return str(value)


def render(table: dict, fmt: str) -> str:
    labels = [c["label"] for c in table["columns"]]
    rows = []
    for row in table["rows"]:
        cells = [row["metric"] + (f" [{row['unit']}]" if row["unit"] else "")]
        for i, value in enumerate(row["values"]):
            text = _cell(value)
            if i and row["delta"][i] is not None:
                pct = row["delta_pct"][i]
                text += f" ({row['delta'][i]:+.4g}" + (f", {pct:+.1f}%" if pct is not None else "") + ")"
            cells.append(text)
        rows.append(cells)
    header = ["metric", *labels]
    if fmt == "csv":
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(header)
        writer.writerows([[row["metric"], *("" if v is None else v for v in row["values"])] for row in table["rows"]])
        return out.getvalue()
    if fmt == "md":
        lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
        lines += ["| " + " | ".join(r) + " |" for r in rows]
        return "\n".join(lines) + "\n"
    widths = [max(len(str(r[i])) for r in [header, *rows]) for i in range(len(header))]
    return "\n".join("  ".join(str(c).ljust(widths[i]) for i, c in enumerate(r)) for r in [header, *rows]) + "\n"
