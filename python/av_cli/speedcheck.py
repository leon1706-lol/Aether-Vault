"""Timing probes for av's hot paths.

Used by `av doctor --speed` (real repo, read-only snapshot) and `av test --speed`
(synthetic fixtures, regression-trackable across runs). Pure logic only — no click,
no printing — so both commands can format the results however fits their own output
style. Takes `load_config`/`iter_working_files` as parameters rather than importing
them from `.main`, to avoid a circular import (main.py imports this module).
"""

import json
import os
import statistics
import subprocess
import time
import uuid
from pathlib import Path
from typing import Callable

from av_engine.index import Index

Probe = tuple[str, float]  # (label, elapsed_ms)
# (label, samples_ms, median_ms, budget_ms, budget_class) — the perf gate's median-of-N
# view of a probe. budget_class is "cpu" or "disk"; this module only classifies, the gate
# (tests/test_perf_gate.py) owns what multiplier each class gets.
SampledProbe = tuple[str, list, float, float | None, str]

SYNTHETIC_ENTRY_COUNT = 500
SYNTHETIC_FILE_COUNT = 2000
SYNTHETIC_OBJECT_COUNT = 1000
SYNTHETIC_COMMIT_ENTRY_COUNT = 300
# 150, not 500 -- still 5x `av log`'s default --limit, enough depth to catch a real
# algorithmic regression while keeping the probe's absolute cost reasonable.
SYNTHETIC_LOG_COMMIT_COUNT = 150

# How many times the perf gate samples each probe. The first sample is always discarded
# as a warm-up -- first-touch disk cache/OS scheduler noise was the dominant source of
# single-shot flakiness; median-of-N removes that without loosening the real threshold.
PROBE_SAMPLES = 5

# Soft advisory budgets in ms, keyed by label prefix -- exceeding one only flags a row as
# SLOW in the printed table, it never fails the command or the test suite. Set generously
# above typical cold-disk timings so only a real regression trips the flag.
_BUDGETS_MS = {
    "Index.save()": 150.0,
    "Index.load()": 150.0,
    "load_config()": 50.0,
    "iter_working_files()": 200.0,
    "Storage stats": 1000.0,
    "semdiff.diff_trees()": 100.0,
    "commit_staged()": 250.0,
    "compute_status()": 600.0,
    "log()": 300.0,
}

# Which multiplier family (see test_perf_gate.py) each probe belongs to. CPU probes (pure
# in-memory work) are far more repeatable than disk probes (filesystem I/O), so they get
# a tighter multiplier. Unrecognized labels default to "disk", the more lenient class.
_BUDGET_CLASS = {
    "semdiff.diff_trees()": "cpu",
}


# Peak-RSS budgets (MB, whole `av` process tree) for tests/test_memory_gate.py -- measured
# V1.6.3 values x1.25, see development/MEMORY.md. Judged only when AV_MEMORY_GATE=1;
# AV_MEMORY_BUDGET_MULTIPLIER (default 1.5) absorbs allocator/OS variance across CI runners.
_MEMORY_BUDGETS_MB = {
    "status_cold": 40.0,              # 300-file repo, AV_NO_DAEMON=1
    "add_safetensors_64mib": 80.0,    # one 64 MiB file (2 x 32 MiB layers): single worker
    "add_many_safetensors": 210.0,    # 4 x 32 MiB files in one add: workers x (32+2) + baseline
    "commit": 70.0,                   # --no-upload over the same repo
}


def _memory_budget_for(label: str) -> float | None:
    return _MEMORY_BUDGETS_MB.get(label)


def _budget_for(label: str) -> float | None:
    for prefix, budget in _BUDGETS_MS.items():
        if label.startswith(prefix):
            return budget
    return None


def _budget_class_for(label: str) -> str:
    for prefix, cls in _BUDGET_CLASS.items():
        if label.startswith(prefix):
            return cls
    return "disk"


def _time_ms(fn: Callable[[], object]) -> float:
    start = time.perf_counter()
    fn()
    return (time.perf_counter() - start) * 1000


def storage_stats(av_dir: Path) -> dict:
    """Object/commit/ref counts under an `.av/` directory.

    Deliberately reimplemented here rather than imported from av_server.storage —
    av_cli has no runtime dependency on the server package, and this only needs
    the same counts, not the server's full CASStorage API.
    """
    objects_dir = av_dir / "objects"
    commits_dir = av_dir / "commits"
    refs_dir = av_dir / "refs"

    total_objects = 0
    total_size = 0
    if objects_dir.is_dir():
        for root, _, files in os.walk(objects_dir):
            for f in files:
                total_objects += 1
                total_size += (Path(root) / f).stat().st_size

    total_commits = len(list(commits_dir.glob("*.json"))) if commits_dir.is_dir() else 0
    total_refs = sum(len(files) for _, _, files in os.walk(refs_dir)) if refs_dir.is_dir() else 0

    return {
        "total_objects": total_objects,
        "total_commits": total_commits,
        "total_refs": total_refs,
        "total_size_bytes": total_size,
    }


def run_real_repo_probes(
    repo_root: Path,
    load_config: Callable[[Path], dict],
    iter_working_files: Callable[[Path], object],
) -> list[Probe]:
    """Read-only timing snapshot of the real, current repo. Never mutates `.av/`."""
    av_dir = repo_root / ".av"
    entry_count = len(Index(repo_root).entries)

    return [
        (f"Index.load() (.av/index, {entry_count} entries)", _time_ms(lambda: Index(repo_root))),
        ("load_config()", _time_ms(lambda: load_config(repo_root))),
        ("iter_working_files() (real tree)", _time_ms(lambda: list(iter_working_files(repo_root, repo_root=repo_root)))),
        ("Storage stats (.av/objects)", _time_ms(lambda: storage_stats(av_dir))),
    ]


def run_synthetic_probes(
    load_config: Callable[[Path], dict],
    iter_working_files: Callable[[Path], object],
    tmp_root: Path,
) -> list[tuple[str, float, float | None]]:
    """Timing probes against disposable synthetic fixtures under `tmp_root`.

    Repeatable and comparable across runs/machines, since fixture sizes are fixed
    constants rather than whatever happens to be in a real repo.
    """
    av_dir = tmp_root / ".av"
    av_dir.mkdir()
    results: list[tuple[str, float, float | None]] = []

    idx = Index(tmp_root)
    for i in range(SYNTHETIC_ENTRY_COUNT):
        idx.entries[f"file_{i}.py"] = {
            "hash": uuid.uuid4().hex,
            "size": 1024,
            "mtime_ns": 0,
            "type": "code",
            "staged": True,
            "pointer": None,
        }
    label = f"Index.save() ({SYNTHETIC_ENTRY_COUNT} entries)"
    results.append((label, _time_ms(idx.save), _budget_for(label)))

    label = f"Index.load() ({SYNTHETIC_ENTRY_COUNT} entries)"
    results.append((label, _time_ms(lambda: Index(tmp_root)), _budget_for(label)))

    config_path = av_dir / "config"
    config_path.write_text(json.dumps({"lfs_threshold_mb": 50, "remote_url": "http://localhost:8000"}))
    label = "load_config()"
    results.append((label, _time_ms(lambda: load_config(tmp_root)), _budget_for(label)))

    work_dir = tmp_root / "src"
    work_dir.mkdir()
    for i in range(SYNTHETIC_FILE_COUNT):
        (work_dir / f"f_{i}.txt").write_text("x")
    label = f"iter_working_files() ({SYNTHETIC_FILE_COUNT} files)"
    # repo_root=tmp_root explicitly: without it, iter_working_files() falls back to
    # find_repo_root() walking up from the PROCESS's real CWD (wherever this benchmark
    # happens to be invoked from -- e.g. this very checkout) rather than this disposable
    # fixture directory, and picks up that unrelated real project's own .gitignore by
    # accident. This was a real, confirmed measurement bug (Probleme.md) behind the
    # "iter_working_files() 9x regression" the perf-history table showed after V1.5.0 added
    # .gitignore support -- not a real regression in the function's own algorithm.
    results.append((label, _time_ms(lambda: list(iter_working_files(tmp_root, repo_root=tmp_root))), _budget_for(label)))

    objects_dir = av_dir / "objects"
    for i in range(SYNTHETIC_OBJECT_COUNT):
        h = uuid.uuid4().hex + uuid.uuid4().hex[:32]
        shard = objects_dir / h[:2]
        shard.mkdir(parents=True, exist_ok=True)
        (shard / h[2:]).write_bytes(b"x" * 64)
    label = f"Storage stats ({SYNTHETIC_OBJECT_COUNT} objs)"
    results.append((label, _time_ms(lambda: storage_stats(av_dir)), _budget_for(label)))

    # Semantic-diff cost over a synthetic 500-entry tree pair (a third carry chunk
    # manifests, mirroring a checkpoint-heavy repo) -- the path `av diff`/.avh ride.
    from av_engine.semdiff import diff_trees

    def _synth_tree(chunked_every: int) -> dict:
        tree: dict = {}
        for i in range(SYNTHETIC_ENTRY_COUNT):
            entry = {
                "hash": uuid.uuid4().hex,
                "size": 1024,
                "type": "artifact" if i % 3 == 0 else "code",
                "layers": [],
                "chunks": [],
            }
            if i % 3 == 0:
                entry["chunks"] = [
                    {"hash": uuid.uuid4().hex, "size": 512, "offset": 0}
                    for _ in range(4)
                ]
            tree[f"file_{i}.bin"] = entry
        del chunked_every
        return tree

    old_tree = _synth_tree(3)
    new_tree = _synth_tree(3)
    # Keep half the population identical so the reuse branch is exercised, not just churn.
    for i in range(0, SYNTHETIC_ENTRY_COUNT, 2):
        new_tree[f"file_{i}.bin"] = dict(old_tree[f"file_{i}.bin"])
    label = f"semdiff.diff_trees() ({SYNTHETIC_ENTRY_COUNT} entries)"
    results.append((label, _time_ms(lambda: diff_trees(old_tree, new_tree)),
                    _budget_for(label)))

    # commit_staged() end-to-end. Imported lazily, not at module level, because core.py
    # imports this module, so a top-level import here would be circular.
    from .core import commit_staged

    commit_dir = tmp_root / "commit_probe"
    commit_av_dir = commit_dir / ".av"
    (commit_av_dir / "commits").mkdir(parents=True)
    (commit_av_dir / "refs" / "heads").mkdir(parents=True)
    (commit_av_dir / "objects").mkdir()
    (commit_av_dir / "HEAD").write_text("ref: refs/heads/main\n")
    (commit_av_dir / "refs" / "heads" / "main").write_text("")
    (commit_av_dir / "config").write_text(json.dumps({
        "lfs_threshold_mb": 50,
        # Deliberately a closed port, not the default localhost:8000 — this machine may
        # genuinely have a real av_server listening there (e.g. `docker compose up`), and
        # this probe must never depend on luck (or worse, push a synthetic commit into a
        # live registry) to stay network-free. defer_upload=True below skips the network
        # entirely regardless, but this is the belt to that braces.
        "remote_url": "http://127.0.0.1:1",
    }))
    commit_idx = Index(commit_dir)
    for i in range(SYNTHETIC_COMMIT_ENTRY_COUNT):
        commit_idx.entries[f"commit_file_{i}.py"] = {
            "hash": uuid.uuid4().hex,
            "size": 1024,
            "mtime_ns": 0,
            "type": "code",
            "staged": True,
            "pointer": None,
        }
    commit_idx.save()
    label = f"commit_staged() ({SYNTHETIC_COMMIT_ENTRY_COUNT} entries)"
    results.append((
        label,
        _time_ms(lambda: commit_staged(
            commit_dir, "speedcheck probe", defer_upload=True, result_sink=lambda _r: None,
        )),
        _budget_for(label),
    ))

    # compute_status(), reusing the 2000-file tree above with a fresh Index deliberately
    # mismatched: every 4th file untracked, the rest split staged/needs-compare, so all
    # four status branches actually execute.
    from .core import compute_status

    status_idx = Index(tmp_root)
    for i in range(SYNTHETIC_FILE_COUNT):
        if i % 4 == 0:
            continue  # left untracked on purpose
        status_idx.entries[f"src/f_{i}.txt"] = {
            "hash": "deadbeef",
            "size": 1,
            "mtime_ns": 0,
            "type": "code",
            "staged": (i % 4 == 1),
            "pointer": None,
        }
    label = f"compute_status() ({SYNTHETIC_FILE_COUNT} files)"
    results.append((
        label, _time_ms(lambda: compute_status(tmp_root, status_idx)), _budget_for(label),
    ))

    # log() -- walk_history() over a synthetic linear chain, built by writing commit JSON
    # directly (real commit_staged() calls would be far slower to set up at this scale).
    from av_engine import history

    log_dir = tmp_root / "log_probe"
    log_commits_dir = log_dir / ".av" / "commits"
    log_commits_dir.mkdir(parents=True)
    log_refs_dir = log_dir / ".av" / "refs" / "heads"
    log_refs_dir.mkdir(parents=True)
    prev_hash: str | None = None
    tip_hash = ""
    for i in range(SYNTHETIC_LOG_COMMIT_COUNT):
        h = uuid.uuid4().hex + uuid.uuid4().hex[:32]  # 64 hex chars, sha256-shaped
        commit_data = {
            "hash": h,
            "parents": [prev_hash] if prev_hash else [],
            "author": "speedcheck",
            "timestamp": "2026-01-01T00:00:00+00:00",
            "message": f"synthetic commit {i}",
            "tree": {},
            "tags": [],
            "metrics": {},
        }
        (log_commits_dir / f"{h}.json").write_text(json.dumps(commit_data))
        prev_hash = h
        tip_hash = h
    (log_dir / ".av" / "HEAD").write_text("ref: refs/heads/main\n")
    (log_refs_dir / "main").write_text(tip_hash)
    label = f"log() ({SYNTHETIC_LOG_COMMIT_COUNT} commits)"
    results.append((
        label,
        _time_ms(lambda: history.walk_history(log_dir, tip_hash, SYNTHETIC_LOG_COMMIT_COUNT)),
        _budget_for(label),
    ))

    return results


def run_synthetic_probes_sampled(
    load_config: Callable[[Path], dict],
    iter_working_files: Callable[[Path], object],
    tmp_root: Path,
    samples: int | None = None,
) -> list[SampledProbe]:
    """Median-of-N view of run_synthetic_probes(), for the perf gate. Runs the full probe
    battery `samples` times in fresh subdirectories, then returns the median alongside the
    full sample vector and each probe's budget class -- the gate applies its own tolerance
    policy on top rather than this module baking one in. `samples` defaults to
    `PROBE_SAMPLES`, overridable via `AV_PERF_SAMPLES`. An explicit warm pass runs before
    any counted sample, discarded entirely, for disk-noise immunity."""
    if samples is None:
        env_override = os.environ.get("AV_PERF_SAMPLES")
        try:
            samples = int(env_override) if env_override else PROBE_SAMPLES
        except ValueError:
            samples = PROBE_SAMPLES  # malformed override — fall back rather than crash the gate
    if samples < 1:
        raise ValueError("samples must be >= 1")

    warm_dir = tmp_root / "warm"
    warm_dir.mkdir()
    run_synthetic_probes(load_config, iter_working_files, warm_dir)

    per_run: list[list[tuple[str, float, float | None]]] = []
    for i in range(samples):
        sample_dir = tmp_root / f"sample_{i}"
        sample_dir.mkdir()
        per_run.append(run_synthetic_probes(load_config, iter_working_files, sample_dir))

    # Drop the warm-up run when there's more than one sample to drop it from.
    kept = per_run[1:] if len(per_run) > 1 else per_run
    labels = [label for label, _, _ in per_run[0]]

    sampled: list[SampledProbe] = []
    for pos, label in enumerate(labels):
        values = [run[pos][1] for run in kept]
        budget = per_run[0][pos][2]
        sampled.append((label, values, statistics.median(values), budget, _budget_class_for(label)))
    return sampled


# ---------------------------------------------------------------------------
# av CLI, end-to-end (real subprocess timings, shared with
# scripts/run_benchmark_comparison.py's cross-tool README comparison)
# ---------------------------------------------------------------------------

CLI_CODE_FILE_COUNT = 50
CLI_CODE_FILE_SIZE = 1024  # 1 KB each — stand-in for source/config files
CLI_LARGE_FILE_COUNT = 10
CLI_LARGE_FILE_SIZE = 2 * 1024 * 1024  # 2 MB each — stand-in for model/dataset files


def populate_cli_fixture(root: Path) -> None:
    for i in range(CLI_CODE_FILE_COUNT):
        (root / f"src_{i}.py").write_text("x" * CLI_CODE_FILE_SIZE)
    for i in range(CLI_LARGE_FILE_COUNT):
        (root / f"model_{i}.bin").write_bytes(b"x" * CLI_LARGE_FILE_SIZE)


def await_daemon(av_path: str, repo_root: Path, timeout_s: float = 15.0) -> bool:
    """Polls `av daemon status --output json` (untimed) until it reports a running daemon
    for `repo_root`, then primes the launcher with one `av status`, or `timeout_s` elapses. Called after a benchmark's untimed setup commit
    so the *timed* add/status/commit that follows hits an already-warm daemon -- the product
    default (WS1b) -- rather than paying a cold auto-spawn mid-measurement. A no-op (returns
    False immediately) when `AV_NO_DAEMON` is set in the environment these subprocesses will
    inherit, since no daemon will ever come up in that mode. Never raises: any subprocess or
    parse failure is treated as "not running yet" and the poll simply continues."""
    if os.environ.get("AV_NO_DAEMON", "").strip().lower() in ("1", "true", "yes"):
        return False
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            result = subprocess.run(
                [av_path, "--output", "json", "daemon", "status"],
                cwd=repo_root, capture_output=True, text=True, timeout=5,
            )
            data = json.loads(result.stdout)
            if data.get("data", {}).get("running"):
                # One untimed eligible command: the native launcher's discovery file is only
                # written by a first fallback round trip, which `daemon status` never makes.
                subprocess.run([av_path, "status"], cwd=repo_root, capture_output=True, timeout=15)
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def probe_ms(probes: list[Probe], label_prefix: str) -> float | None:
    """Looks a probe up by its label's prefix instead of a positional index into the list
    `run_av_cli_probes` returns -- the exact bug this replaces (Probleme.md): a new probe
    inserted at the front of that list silently shifted every positional consumer's labels
    without either of them making a sound. Returns None if no label matches."""
    for label, value in probes:
        if label.startswith(label_prefix):
            return value
    return None


def run_av_cli_probes(
    av_path: str,
    tmp_root: Path,
    *,
    commit_upload: bool = True,
    env: dict | None = None,
    warm_daemon: bool = False,
) -> list[Probe]:
    """Times the real `av` binary (init/add/commit) as subprocesses against the shared
    CLI fixture. Caller resolves/checks `av_path` (e.g. via `shutil.which`) and provides
    a disposable `tmp_root` — this never touches a real repo.

    `commit_upload=False` appends `--no-upload` to the commit step, so its timing is a pure
    local finalize -- the same semantics as `git commit`/`dvc commit` (neither ever touches
    a network), rather than including a synchronous registry round trip DVC/Git LFS's own
    commit numbers never pay. `env` is merged over the current process environment for every
    subprocess (e.g. `AV_NO_UPDATE_CHECK=1` so `av init` doesn't make a PyPI call that Git's
    and DVC's own `init` never would). `warm_daemon=True` inserts one untimed `av status`
    right after `init` and waits (`await_daemon`) for the daemon it triggers to come up
    before the *timed* `add` step -- the product default (WS1b) is an auto-spawned daemon,
    and a real user's second command in a session hits it warm, not cold; without this, the
    very first allowlisted probe in this list would pay the one-time spawn cost that no
    later real invocation in the same repo ever would.
    """
    populate_cli_fixture(tmp_root)
    file_count = CLI_CODE_FILE_COUNT + CLI_LARGE_FILE_COUNT
    commit_args = [av_path, "commit", "-m", "speedcheck"]
    if not commit_upload:
        commit_args.append("--no-upload")
    steps = [
        # Pure interpreter/import-startup floor, isolated from any real work below --
        # the scoreboard metric for import-graph regressions (V1.5.0 perf work).
        ("av --version", [av_path, "--version"]),
        ("av init", [av_path, "init", "--mode", "local", "--yes", "--no-repl"]),
        (f"av add . ({file_count} files)", [av_path, "add", "."]),
        ("av commit", commit_args),
    ]
    # `env` only added to the subprocess.run() kwargs when actually given -- some callers
    # (and their test doubles, e.g. tests/test_cli.py's `av test --speed` fakes) don't
    # expect an `env=` keyword at all, and plain omission is equivalent to `env=None` for a
    # real subprocess anyway (both mean "inherit the current environment").
    run_kwargs: dict = {"cwd": tmp_root}
    if env:
        run_kwargs["env"] = {**os.environ, **env}
    results: list[Probe] = []
    for label, args in steps:
        if warm_daemon and label.startswith("av add"):
            subprocess.run([av_path, "status"], **run_kwargs)  # untimed: triggers auto-spawn
            await_daemon(av_path, tmp_root)
        start = time.perf_counter()
        subprocess.run(args, **run_kwargs)
        results.append((label, (time.perf_counter() - start) * 1000))
    return results
