"""Reproducibility: record what decides whether a rerun matches, then run it again and compare."""
from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

from av_core.errors import AVError
from av_engine.commitpath import resolve_run_id

from .. import contracts
from .repro_state import STATE_ENV, capture as capture_state


class ReproError(Exception):
    """A check that cannot run or did not reproduce; `data` carries the per-item report."""

    def __init__(self, message: str, data: dict | None = None):
        super().__init__(message)
        self.data = data


def _repro_file(repo_root, run_id: str):
    return repo_root / ".av" / "repro" / f"{run_id}.json"


def capture(request: contracts.CaptureRepro, context) -> dict:
    repo_root = context.root
    run_id = resolve_run_id(repo_root, request.run_id) or "current"
    path = _repro_file(repo_root, run_id)
    state = capture_state(path)
    if request.command or request.outputs:
        state["recipe"] = {"command": request.command, "outputs": list(request.outputs)}
        path.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8", newline="\n")
    return {"run_id": run_id, "path": str(path), "torch": "torch" in state, "numpy": "numpy_random" in state,
            "recipe": state.get("recipe")}


def _snapshot_outputs(repo_root, patterns, dest) -> dict[str, str]:
    """Copy files matching the globs aside so the rerun can overwrite them; {rel: copy}."""
    kept: dict[str, str] = {}
    for pattern in patterns:
        for path in sorted(repo_root.glob(pattern)):
            if path.is_file():
                rel = str(path.relative_to(repo_root)).replace(os.sep, "/")
                target = dest / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)
                kept[rel] = str(target)
    return kept


def _compare_file(before: str, after: str, rtol: float, atol: float) -> dict:
    from av_engine.sci import arrays, formats

    kind = formats.detect(before)
    if kind and kind != "notebook":
        try:
            with formats.open_container(before, kind) as old, formats.open_container(after, kind) as new:
                if set(old.arrays) != set(new.arrays):
                    return {"ok": False, "reason": "array names differ"}
                worst = 0.0
                for name, ref in old.arrays.items():
                    if not (ref.readable and new.arrays[name].readable):
                        continue
                    result = arrays.compare(new.arrays[name], ref, rtol=rtol, atol=atol, device="cpu")
                    if not result["allclose"]:
                        return {"ok": False, "reason": f"{name} differs (max_abs {result['max_abs']})"}
                    worst = max(worst, result["max_abs"] or 0.0)
                return {"ok": True, "max_abs": worst}
        except formats.SciError:
            pass

    def digest(path):
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    same = digest(before) == digest(after)
    return {"ok": same, "reason": None if same else "bytes differ"}


def _command_of(repo_root, run_id: str, command: str | None, recipe: dict) -> list[str]:
    """The argv to run again: the given command, else the recorded one, else the sweep trial's."""
    from .sweeps import build_argv, list_sweeps, load_sweep

    argv = None
    if command is None and recipe.get("command") is None:
        for row in list_sweeps(repo_root):
            sweep = load_sweep(repo_root, row["id"])
            for trial in sweep["trials"]:
                if trial.get("run_id") == run_id:
                    argv = build_argv(sweep["spec"]["command"], trial["params"],
                                      trial_dir="{trial_dir}", trial=trial["index"])
    chosen = command or recipe.get("command")
    if chosen:
        argv = build_argv(chosen, {}, trial_dir="{trial_dir}", trial=0)
    if not argv:
        raise ReproError(f"no command to re-run for {run_id}: pass --cmd, or record one with "
                         "`av repro capture --run ID --cmd ...`")
    return argv


def _metric_rows(reference: dict, fresh: dict, wanted_csv: str | None, rtol: float, atol: float) -> list[dict]:
    wanted = [m.strip() for m in wanted_csv.split(",") if m.strip()] if wanted_csv else sorted(reference)
    rows = []
    for key in wanted:
        if key.endswith("__unit"):
            continue
        old, new = reference.get(key), fresh.get(key)
        if isinstance(old, (int, float)) and isinstance(new, (int, float)):
            good = math.isclose(new, old, rel_tol=rtol, abs_tol=atol)
        else:
            good = old == new and old is not None
        rows.append({"metric": key, "reference": old, "rerun": new, "ok": bool(good)})
    return rows


def check_run(repo_root, run_id: str, *, command: str | None = None, rtol: float = 1e-6, atol: float = 0.0,
              metrics_csv: str | None = None, outputs: tuple = (), timeout: int = 3600) -> dict:
    """Re-run a run's command and compare; the shared body of `av repro check` and the SDK."""
    from .runtable import run_metrics
    from .sweeps import _read_trial_metrics

    recorded = {}
    state_file = _repro_file(repo_root, run_id)
    if state_file.is_file():
        recorded = json.loads(state_file.read_text(encoding="utf-8"))
    recipe = recorded.get("recipe") or {}
    argv = _command_of(repo_root, run_id, command, recipe)
    reference, _source = run_metrics(repo_root, run_id)
    patterns = list(outputs) or list(recipe.get("outputs") or [])
    if not reference and not patterns:
        raise ReproError(f"nothing to compare for {run_id}: it has no recorded metrics and no --outputs")

    temp = Path(tempfile.mkdtemp(prefix="av-repro-"))
    try:
        kept = _snapshot_outputs(repo_root, patterns, temp / "before")
        trial_dir = temp / "trial"
        trial_dir.mkdir()
        new_run = str(uuid.uuid4())
        argv = [a.replace("{trial_dir}", str(trial_dir)) for a in argv]
        env = {**os.environ, "AV_RUN_ID": new_run, "AV_TRIAL_DIR": str(trial_dir)}
        if state_file.is_file():
            env[STATE_ENV] = str(state_file)
        try:
            proc = subprocess.run(argv, cwd=repo_root, env=env, capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ReproError(f"could not re-run {' '.join(argv)}: {error}")
        if proc.returncode != 0:
            raise ReproError(f"the re-run exited {proc.returncode}: {(proc.stdout + proc.stderr)[-400:]}")
        metric_rows = _metric_rows(reference, _read_trial_metrics(repo_root, trial_dir, new_run), metrics_csv, rtol, atol)
        output_rows = []
        for rel, before in kept.items():
            after = repo_root / rel
            if not after.is_file():
                output_rows.append({"path": rel, "ok": False, "reason": "not produced by the re-run"})
            else:
                output_rows.append({"path": rel, **_compare_file(before, str(after), rtol, atol)})
    finally:
        shutil.rmtree(temp, ignore_errors=True)
    ok = all(r["ok"] for r in metric_rows) and all(r["ok"] for r in output_rows)
    data = {"run_id": run_id, "ok": ok, "rtol": rtol, "atol": atol, "metrics": metric_rows, "outputs": output_rows}
    if not ok:
        bad = [r["metric"] for r in metric_rows if not r["ok"]] + [r["path"] for r in output_rows if not r["ok"]]
        raise ReproError(f"run {run_id} did not reproduce: {', '.join(bad)}", data)
    return data


def check(request: contracts.CheckRepro, context) -> dict:
    try:
        return check_run(context.root, request.run_id, command=request.command, rtol=request.rtol, atol=request.atol,
                         metrics_csv=request.metrics, outputs=request.outputs, timeout=request.timeout)
    except ReproError as error:
        raise AVError("validation", str(error), error.data) from None
