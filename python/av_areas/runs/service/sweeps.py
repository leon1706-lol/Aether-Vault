"""Hyper-parameter sweeps (V1.8.0). A sweep is a spec expanded into trials; each trial runs as a
child run (AV_RUN_ID set, so its commits file under it) and its metrics land in
`.av/sweeps/<id>.json`. Local-first: nothing here needs a registry."""
from __future__ import annotations

import datetime
import json
import math
import os
import random
import re
import shlex
import subprocess
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from av_engine.fsutil import atomic_write_json

_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


class SweepError(ValueError):
    """A bad spec or request; the command layer turns it into a `validation` failure."""


def sweeps_dir(repo_root: Path) -> Path:
    return repo_root / ".av" / "sweeps"


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def load_spec(path: str) -> dict:
    """A sweep spec from JSON, or YAML when PyYAML is installed."""
    text = Path(path).read_text(encoding="utf-8")
    if path.lower().endswith((".yaml", ".yml")):
        try:
            import yaml
        except ImportError:
            raise SweepError("YAML specs need PyYAML: pip install aether-vault[sci]") from None
        spec = yaml.safe_load(text)
    else:
        try:
            spec = json.loads(text)
        except ValueError as error:
            raise SweepError(f"{path} is not valid JSON: {error}") from None
    return validate_spec(spec)


def validate_spec(spec) -> dict:
    if not isinstance(spec, dict):
        raise SweepError("a sweep spec must be an object with params/command/metric")
    params = spec.get("params")
    if not isinstance(params, dict) or not params:
        raise SweepError("spec.params must be a non-empty object")
    for name, domain in params.items():
        if isinstance(domain, list):
            if not domain:
                raise SweepError(f"params.{name}: empty list")
        elif isinstance(domain, dict):
            bounds = [domain.get("low"), domain.get("high")]
            if not all(isinstance(b, (int, float)) and not isinstance(b, bool) for b in bounds) or not bounds[0] <= bounds[1]:
                raise SweepError(f"params.{name}: a range needs numeric low <= high")
            if domain.get("log") and domain["low"] <= 0:
                raise SweepError(f"params.{name}: a log range needs low > 0")
        else:
            raise SweepError(f"params.{name}: expected a list of values or a {{low, high}} range")
    command = spec.get("command")
    if not isinstance(command, str) or not command.strip():
        raise SweepError("spec.command must be a command template, e.g. 'python train.py --lr {lr}'")
    unknown = sorted(set(_PLACEHOLDER.findall(command)) - set(params) - {"trial_dir", "trial"})
    if unknown:
        raise SweepError(f"command uses {{{unknown[0]}}} but params has no such key")
    if not isinstance(spec.get("metric"), str) or not spec["metric"]:
        raise SweepError("spec.metric (the metric to optimise) is required")
    if spec.get("direction", "min") not in ("min", "max"):
        raise SweepError("spec.direction must be 'min' or 'max'")
    return spec


def expand_trials(spec: dict, *, random_k: int | None, seed: int) -> list[dict]:
    """Trial parameter sets: the grid (default; lists only) or `random_k` seeded samples."""
    params = spec["params"]
    if random_k is None:
        ranges = [n for n, d in params.items() if isinstance(d, dict)]
        if ranges:
            raise SweepError(f"params.{ranges[0]} is a range; use --random K to sample, or give a list for a grid")
        trials = [{}]
        for name, values in params.items():
            trials = [{**t, name: v} for t in trials for v in values]
        return trials
    if random_k < 1:
        raise SweepError("--random needs K >= 1")
    rng = random.Random(seed)
    trials = []
    for _ in range(random_k):
        trial = {}
        for name, domain in params.items():
            if isinstance(domain, list):
                trial[name] = rng.choice(domain)
            elif domain.get("log"):
                trial[name] = math.exp(rng.uniform(math.log(domain["low"]), math.log(domain["high"])))
            else:
                trial[name] = rng.uniform(domain["low"], domain["high"])
            if isinstance(domain, dict) and domain.get("int"):
                trial[name] = int(round(trial[name]))
        trials.append(trial)
    return trials


def _slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-").lower() or "sweep"


def create_sweep(repo_root: Path, name: str, spec: dict, *, random_k: int | None, seed: int) -> dict:
    trials = expand_trials(spec, random_k=random_k, seed=seed)
    sweep = {"id": f"{_slug(name)}-{uuid.uuid4().hex[:6]}", "name": name, "spec": spec,
             "mode": "random" if random_k else "grid", "seed": seed, "status": "created",
             "created_at": now_iso(), "run_id": None,
             "trials": [{"index": i, "params": p, "run_id": None, "status": "pending", "exit_code": None,
                         "metrics": {}, "started_at": None, "finished_at": None}
                        for i, p in enumerate(trials)]}
    save_sweep(repo_root, sweep)
    return sweep


def save_sweep(repo_root: Path, sweep: dict) -> None:
    sweeps_dir(repo_root).mkdir(parents=True, exist_ok=True)
    atomic_write_json(sweeps_dir(repo_root) / f"{sweep['id']}.json", sweep)


def load_sweep(repo_root: Path, sweep_id: str) -> dict:
    path = sweeps_dir(repo_root) / f"{sweep_id}.json"
    if not path.is_file():
        matches = sorted(sweeps_dir(repo_root).glob(f"{sweep_id}*.json")) if sweeps_dir(repo_root).is_dir() else []
        if len(matches) != 1:
            raise SweepError(f"no sweep '{sweep_id}' (see `av sweep list`)")
        path = matches[0]
    return json.loads(path.read_text(encoding="utf-8"))


def list_sweeps(repo_root: Path) -> list[dict]:
    root = sweeps_dir(repo_root)
    if not root.is_dir():
        return []
    rows = []
    for path in sorted(root.glob("*.json")):
        try:
            sweep = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        states = [t["status"] for t in sweep["trials"]]
        rows.append({"id": sweep["id"], "name": sweep["name"], "status": sweep["status"], "mode": sweep["mode"],
                     "trials": len(states), "done": states.count("completed"), "failed": states.count("failed"),
                     "metric": sweep["spec"]["metric"], "created_at": sweep["created_at"]})
    return sorted(rows, key=lambda r: r["created_at"])


def build_argv(command: str, params: dict, *, trial_dir: str, trial: int) -> list[str]:
    """The trial's argv: the template is split BEFORE substitution, so a parameter value can never
    inject extra arguments or shell syntax. A leading `python` means this interpreter."""
    posix = os.name != "nt"
    tokens = shlex.split(command, posix=posix)
    if not posix:
        tokens = [t[1:-1] if len(t) > 1 and t[0] == t[-1] and t[0] in "\"'" else t for t in tokens]
    values = {**{k: str(v) for k, v in params.items()}, "trial_dir": trial_dir, "trial": str(trial)}
    argv = [_PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), token) for token in tokens]
    if argv and argv[0] in ("python", "python3"):
        argv[0] = sys.executable
    return argv


def best_trial(sweep: dict, metric: str | None = None, direction: str | None = None) -> dict | None:
    metric = metric or sweep["spec"]["metric"]
    direction = direction or sweep["spec"].get("direction", "min")
    scored = [t for t in sweep["trials"]
              if t["status"] == "completed" and isinstance(t["metrics"].get(metric), (int, float))
              and math.isfinite(t["metrics"][metric])]
    if not scored:
        return None
    pick = min if direction == "min" else max
    return pick(scored, key=lambda t: t["metrics"][metric])


def _read_trial_metrics(repo_root: Path, trial_dir: Path, run_id: str) -> dict:
    """metrics.json written by the trial, else the metrics of the newest commit it made."""
    file = trial_dir / "metrics.json"
    if file.is_file():
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except ValueError:
            pass
    from av_areas.runs.service.runtable import commit_metrics_for_run

    return commit_metrics_for_run(repo_root, run_id)


def run_sweep(repo_root: Path, sweep: dict, *, parallel: int, use_sandbox: bool, dry_run: bool,
              timeout: int | None = None, only_pending: bool = True) -> dict:
    """Run the pending trials; the sweep file is rewritten (atomically) after every trial so a
    crash or Ctrl-C loses at most the trial in flight."""
    from av_areas.runs.command.run import _register_remote
    from av_engine.commitpath import capture_code_pointer
    from av_engine.repo import load_config

    spec = sweep["spec"]
    todo = [t for t in sweep["trials"] if t["status"] in (("pending", "failed") if only_pending else ("pending",))]
    plan = []
    for trial in todo:
        trial_dir = sweeps_dir(repo_root) / sweep["id"] / f"trial-{trial['index']:03d}"
        argv = build_argv(spec["command"], trial["params"], trial_dir=str(trial_dir), trial=trial["index"])
        plan.append((trial, trial_dir, argv))
    if dry_run:
        return {"sweep": sweep["id"], "dry_run": True,
                "trials": [{"index": t["index"], "params": t["params"], "argv": a} for t, _d, a in plan]}

    cfg = load_config(repo_root)
    code_pointer = capture_code_pointer(repo_root)
    if not sweep.get("run_id"):
        sweep["run_id"] = str(uuid.uuid4())
        _register_remote(repo_root, {"id": sweep["run_id"], "project_id": cfg["project_id"],
                                     "name": f"sweep:{sweep['name']}", "parent_run_id": None,
                                     "code_pointer": code_pointer, "kind": "train", "improver_id": None})
    sweep["status"] = "running"
    save_sweep(repo_root, sweep)
    lock = threading.Lock()

    def execute(item) -> None:
        trial, trial_dir, argv = item
        trial_dir.mkdir(parents=True, exist_ok=True)
        run_id = str(uuid.uuid4())
        with lock:
            trial.update(run_id=run_id, status="running", started_at=now_iso())
            save_sweep(repo_root, sweep)
        _register_remote(repo_root, {"id": run_id, "project_id": cfg["project_id"],
                                     "name": f"{sweep['name']}/{trial['index']}", "parent_run_id": sweep["run_id"],
                                     "code_pointer": code_pointer, "kind": "train", "improver_id": None})
        env = {**os.environ, "AV_RUN_ID": run_id, "AV_TRIAL_DIR": str(trial_dir), "AV_SWEEP_ID": sweep["id"]}
        if use_sandbox:
            argv = [sys.executable, "-c", "from av_cli.main import cli; cli()", "sandbox", "run", "--", *argv]
        try:
            proc = subprocess.run(argv, cwd=repo_root, env=env, capture_output=True, text=True, timeout=timeout)
            code, tail = proc.returncode, (proc.stdout + proc.stderr)[-2000:]
        except subprocess.TimeoutExpired:
            code, tail = 124, f"timed out after {timeout}s"
        except OSError as error:
            code, tail = 127, str(error)
        (trial_dir / "output.log").write_text(tail, encoding="utf-8")
        metrics = _read_trial_metrics(repo_root, trial_dir, run_id) if code == 0 else {}
        with lock:
            trial.update(status="completed" if code == 0 else "failed", exit_code=code, metrics=metrics,
                         finished_at=now_iso())
            save_sweep(repo_root, sweep)
        _finish_remote(repo_root, run_id, code == 0, metrics)

    with ThreadPoolExecutor(max_workers=max(1, parallel)) as pool:
        list(pool.map(execute, plan))
    states = [t["status"] for t in sweep["trials"]]
    sweep["status"] = "completed" if all(s == "completed" for s in states) else "partial"
    save_sweep(repo_root, sweep)
    _finish_remote(repo_root, sweep["run_id"], sweep["status"] == "completed", {})
    return {"sweep": sweep["id"], "dry_run": False, "status": sweep["status"], "ran": len(plan),
            "completed": states.count("completed"), "failed": states.count("failed"),
            "best": best_trial(sweep)}


def _finish_remote(repo_root: Path, run_id: str, ok: bool, metrics: dict) -> None:
    """Best-effort registry update; an unreachable registry never fails a trial."""
    from av_engine import remote

    try:
        client = remote.registry(repo_root)
        if not getattr(client, "locked", False) and client.server_available():
            remote.send(client, "post", f"/api/runs/{run_id}/{'complete' if ok else 'fail'}",
                                json={"metrics_summary": {k: v for k, v in metrics.items()
                                                          if isinstance(v, (int, float, str))}})
    except Exception:
        pass
