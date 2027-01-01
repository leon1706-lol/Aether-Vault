"""av repro (V1.8.0): record what decides whether a rerun matches, and check that it does."""
import hashlib
import json
import math
import os
import shutil
import tempfile
from pathlib import Path

import click

from av_engine.commitpath import resolve_run_id

from av_cli.core import ensure_repo, fail
from av_cli import output


def _repro_file(repo_root, run_id: str):
    return repo_root / ".av" / "repro" / f"{run_id}.json"


@click.group()
def repro() -> None:
    """Reproducibility: capture numerics settings, then check a run reproduces."""


@repro.command("capture")
@click.option("--run", "run_id", default=None, help="Run id to file this under (default: the active run, else 'current').")
@click.option("--cmd", "command", default=None, help="The command that reproduces the run; `repro check` re-runs it.")
@click.option("--outputs", "outputs", multiple=True, help="Glob of output files `repro check` should compare (repeatable).")
def repro_capture(run_id: str | None, command: str | None, outputs: tuple) -> None:
    """Record RNG state, numerics switches and env vars (full RNG capture: `from av_sdk import repro`)."""
    from av_areas.runs.service.repro_state import capture

    repo_root = ensure_repo()
    run_id = resolve_run_id(repo_root, run_id) or "current"
    state = capture(_repro_file(repo_root, run_id))
    if command or outputs:
        state["recipe"] = {"command": command, "outputs": list(outputs)}
        _repro_file(repo_root, run_id).write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8", newline="\n")
    data = {"run_id": run_id, "path": str(_repro_file(repo_root, run_id)), "torch": "torch" in state,
            "numpy": "numpy_random" in state, "recipe": state.get("recipe")}
    if output.finish("repro capture", data):
        return
    click.secho(f"Captured numerics state for {run_id} -> {data['path']}", fg="green")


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


class ReproError(Exception):
    """A check that cannot run or did not reproduce; `data` carries the per-item report."""

    def __init__(self, message: str, data: dict | None = None):
        super().__init__(message)
        self.data = data


def check_run(repo_root, run_id: str, *, command: str | None = None, rtol: float = 1e-6, atol: float = 0.0,
              metrics_csv: str | None = None, outputs: tuple = (), timeout: int = 3600) -> dict:
    """Re-run a run's command and compare; the shared body of `av repro check` and the SDK."""
    import subprocess
    import uuid

    from av_areas.runs.service.repro_state import STATE_ENV
    from av_areas.runs.service.runtable import run_metrics
    from av_areas.runs.service.sweeps import _read_trial_metrics, build_argv

    recorded = {}
    state_file = _repro_file(repo_root, run_id)
    if state_file.is_file():
        recorded = json.loads(state_file.read_text(encoding="utf-8"))
    recipe = recorded.get("recipe") or {}
    argv = None
    if command is None and recipe.get("command") is None:
        from av_areas.runs.service.sweeps import list_sweeps, load_sweep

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
        fresh = _read_trial_metrics(repo_root, trial_dir, new_run)
        wanted = [m.strip() for m in metrics_csv.split(",") if m.strip()] if metrics_csv else sorted(reference)
        metric_rows = []
        for key in wanted:
            if key.endswith("__unit"):
                continue
            old, new = reference.get(key), fresh.get(key)
            if isinstance(old, (int, float)) and isinstance(new, (int, float)):
                good = math.isclose(new, old, rel_tol=rtol, abs_tol=atol)
            else:
                good = old == new and old is not None
            metric_rows.append({"metric": key, "reference": old, "rerun": new, "ok": bool(good)})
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


@repro.command("check")
@click.argument("run_id")
@click.option("--cmd", "command", default=None, help="Command to re-run (default: the one recorded by `repro capture --cmd`, or the sweep trial's).")
@click.option("--rtol", type=float, default=1e-6, show_default=True)
@click.option("--atol", type=float, default=0.0, show_default=True)
@click.option("--metrics", "metrics_csv", default=None, help="Only compare these metrics (comma-separated).")
@click.option("--outputs", "outputs", multiple=True, help="Glob of output files to compare (default: the recorded ones).")
@click.option("--timeout", type=int, default=3600, show_default=True)
def repro_check(run_id: str, command: str | None, rtol: float, atol: float, metrics_csv: str | None,
                outputs: tuple, timeout: int) -> None:
    """Re-run a run's command and compare metrics and output files against the original within tolerance."""
    try:
        data = check_run(ensure_repo(), run_id, command=command, rtol=rtol, atol=atol, metrics_csv=metrics_csv,
                         outputs=outputs, timeout=timeout)
    except ReproError as error:
        fail(None, "validation", str(error), data=error.data)
    if output.finish("repro check", data):
        return
    click.secho(f"Run {run_id} reproduces ({len(data['metrics'])} metric(s), {len(data['outputs'])} output file(s)).", fg="green")
