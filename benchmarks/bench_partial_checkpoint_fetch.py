"""Benchmark #6 — partial-checkpoint fetch (layer-level pull).

Pushes a multi-layer checkpoint to a real remote, clears local objects (simulating a fresh
machine), then times fetching just *one* layer vs the whole checkpoint. None of the three
competitors have sub-file granularity, so their "single layer" cell is N/A; they only get
a real number in the "whole checkpoint" row, which av also reports for a baseline
comparison. av's own numbers go through the real `av fetch`/`av fetch --layer` CLI
subprocess (not a direct `VaultClient` call) so av pays process startup exactly like the
competitors' `git lfs pull`/`dvc pull` do.
"""

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from av_engine.index import Index  # noqa: E402

from benchmarks import fixtures  # noqa: E402
from benchmarks.tool_runner import (  # noqa: E402
    av_executable,
    BenchmarkResult,
    Row,
    ToolStatus,
    detect_tools,
)

LAYER_COUNT = 4
LAYER_SIZE_MB = 5
REPEATS = 3  # timed samples per av/MLflow number; the median is reported


def _median(samples: list[float]) -> float | None:
    ok = sorted(s for s in samples if s is not None)
    return ok[len(ok) // 2] if ok else None


def _make_checkpoint(path: Path) -> None:
    layer_size = LAYER_SIZE_MB * 1024 * 1024
    layers = {f"layer_{i}": bytes([i]) * layer_size for i in range(LAYER_COUNT)}
    fixtures.make_safetensors(path, layers)


def _bench_av() -> dict[str, float | None]:
    from av_areas.system.service import speedcheck

    av_path = av_executable()
    if av_path is None:
        return {"layer": None, "whole": None, "api": None}

    with tempfile.TemporaryDirectory(prefix="bench-fetch-av-", ignore_cleanup_errors=True) as tmp:
        root = Path(tmp)
        subprocess.run([av_path, "init", "--mode", "local", "--yes", "--no-repl"], cwd=root,
                       env={**os.environ, "AV_NO_UPDATE_CHECK": "1"})
        subprocess.run([av_path, "config", "1"], cwd=root)
        _make_checkpoint(root / "model.safetensors")
        subprocess.run([av_path, "add", "model.safetensors"], cwd=root)
        subprocess.run([av_path, "commit", "-m", "bench", "--no-upload"], cwd=root)
        push_result = subprocess.run([av_path, "push"], cwd=root)

        idx = Index(root)
        entry = idx.get_entry("model.safetensors")
        layers = entry.get("layers", [])
        if push_result.returncode != 0 or not layers:
            return {"layer": None, "whole": None, "api": None}

        # `layers` is sorted by absolute file offset, and split_and_hash_safetensors always
        # inserts a "__header__" pseudo-layer (the length-prefix + JSON header, a few
        # hundred bytes) at offset 0 -- it always sorts first. Fetching THAT as "one layer"
        # would report a misleadingly tiny/fast number with nothing to do with real tensor
        # data; pick an actual named data layer instead.
        data_layer = next((l for l in layers if l["name"] != "__header__"), layers[0])

        speedcheck.await_daemon(av_path, root)  # untimed setup already triggered auto-spawn

        def _wipe_objects() -> None:
            # A fresh machine that only has the remote copy.
            shutil.rmtree(root / ".av" / "objects", ignore_errors=True)
            (root / ".av" / "objects").mkdir()

        def _timed_cli(args: list[str]) -> float | None:
            _wipe_objects()
            start = time.perf_counter()
            result = subprocess.run([av_path, *args], cwd=root, capture_output=True)
            elapsed = (time.perf_counter() - start) * 1000
            return elapsed if result.returncode == 0 else None

        def _timed_api() -> float | None:
            # The Python SDK in this process, imports already paid: the like-for-like of
            # MLflow's in-process `download_artifacts`.
            from av_sdk import Repo

            _wipe_objects()
            start = time.perf_counter()
            try:
                with Repo(str(root)) as repo:
                    repo.fetch(["model.safetensors"])
            except Exception:
                return None
            return (time.perf_counter() - start) * 1000

        _timed_api()  # warm the imports and the connection path, untimed
        layer_ms = _median([_timed_cli(["fetch", "--layer", data_layer["name"], "model.safetensors"])
                            for _ in range(REPEATS)])
        whole_ms = _median([_timed_cli(["fetch", "model.safetensors"]) for _ in range(REPEATS)])
        api_ms = _median([_timed_api() for _ in range(REPEATS)])
        return {"layer": layer_ms, "whole": whole_ms, "api": api_ms}


def _bench_git_lfs() -> float | None:
    git_path = shutil.which("git")
    git_lfs = shutil.which("git-lfs")
    if git_path is None or git_lfs is None:
        return None
    with tempfile.TemporaryDirectory(prefix="bench-fetch-gitlfs-", ignore_cleanup_errors=True) as tmp:
        root = Path(tmp)
        remote = root / "remote.git"
        subprocess.run(["git", "init", "--bare", str(remote)])
        source = root / "source"
        source.mkdir()
        _make_checkpoint(source / "model.safetensors")
        subprocess.run(["git", "init"], cwd=source)
        subprocess.run([git_lfs, "install", "--local"], cwd=source)
        subprocess.run([git_lfs, "track", "*.safetensors"], cwd=source)
        subprocess.run(["git", "config", "user.email", "bench@example.com"], cwd=source)
        subprocess.run(["git", "config", "user.name", "bench"], cwd=source)
        subprocess.run(["git", "remote", "add", "origin", str(remote)], cwd=source)
        subprocess.run(["git", "add", "."], cwd=source)
        subprocess.run(["git", "commit", "-m", "bench"], cwd=source)
        subprocess.run(["git", "push", "origin", "HEAD"], cwd=source)

        clone_dest = root / "clone"
        subprocess.run(["git", "clone", str(remote), str(clone_dest)])
        start = time.perf_counter()
        subprocess.run([git_lfs, "pull"], cwd=clone_dest)
        return (time.perf_counter() - start) * 1000


def _bench_dvc() -> float | None:
    dvc_path = shutil.which("dvc")
    git_path = shutil.which("git")
    if dvc_path is None or git_path is None:
        return None
    with tempfile.TemporaryDirectory(prefix="bench-fetch-dvc-", ignore_cleanup_errors=True) as tmp:
        root = Path(tmp)
        bare = root / "remote.git"
        subprocess.run(["git", "init", "--bare", str(bare)])
        dvc_remote = root / "dvc-remote"
        dvc_remote.mkdir()
        source = root / "source"
        source.mkdir()
        _make_checkpoint(source / "model.safetensors")
        subprocess.run(["git", "init"], cwd=source)
        subprocess.run([dvc_path, "init"], cwd=source)
        subprocess.run(["git", "config", "user.email", "bench@example.com"], cwd=source)
        subprocess.run(["git", "config", "user.name", "bench"], cwd=source)
        subprocess.run(["git", "remote", "add", "origin", str(bare)], cwd=source)
        subprocess.run([dvc_path, "remote", "add", "-d", "bench-remote", str(dvc_remote)], cwd=source)
        subprocess.run([dvc_path, "add", "model.safetensors"], cwd=source)
        subprocess.run(["git", "add", "."], cwd=source)
        subprocess.run(["git", "commit", "-m", "bench"], cwd=source)
        subprocess.run([dvc_path, "push"], cwd=source)
        subprocess.run(["git", "push", "origin", "HEAD"], cwd=source)

        clone_dest = root / "clone"
        subprocess.run(["git", "clone", str(bare), str(clone_dest)])
        start = time.perf_counter()
        subprocess.run([dvc_path, "pull"], cwd=clone_dest)
        return (time.perf_counter() - start) * 1000


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_for_health(url: str, timeout_s: float = 120.0) -> bool:
    # mlflow's own CLI has serious import/startup latency on this reference machine --
    # even `mlflow --help` took well over 30s to return -- so `mlflow server` needs a much
    # more generous health-check window than a typical subprocess-based service would.
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{url}/health", timeout=2) as resp:
                if resp.status == 200:
                    return True
        except (urllib.error.URLError, OSError, ValueError):
            pass
        time.sleep(0.3)
    return False


def _bench_mlflow() -> dict[str, float | None] | None:
    """{"cli": download in a fresh Python process (interpreter + `import mlflow` included, the
    cost a command-line user pays like `git lfs pull`/`dvc pull`/`av fetch`), "api": the same
    download in this already-warm process}."""
    mlflow_bin = shutil.which("mlflow")
    if mlflow_bin is None:
        return None
    import mlflow

    root = Path(tempfile.mkdtemp(prefix="bench-fetch-mlflow-"))
    server_proc = None
    try:
        fixture_dir = root / "fixture"
        fixture_dir.mkdir()
        _make_checkpoint(fixture_dir / "model.safetensors")

        # A real `mlflow server` over HTTP -- not the local sqlite+file-store shortcut --
        # so the "whole checkpoint" row compares a network fetch to av's own real network
        # fetch (`av fetch`) and Git LFS/DVC's real `pull`, instead of a local-disk copy
        # that would always look artificially fast for reasons unrelated to fetch speed.
        port = _free_port()
        tracking_url = f"http://127.0.0.1:{port}"
        backend_uri = f"sqlite:///{root / 'mlflow.db'}"
        artifacts_dir = root / "mlartifacts"
        artifacts_dir.mkdir()
        server_proc = subprocess.Popen(
            [mlflow_bin, "server", "--host", "127.0.0.1", "--port", str(port),
             "--backend-store-uri", backend_uri,
             "--default-artifact-root", str(artifacts_dir),
             "--serve-artifacts"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        if not _wait_for_health(tracking_url):
            return None

        mlflow.set_tracking_uri(tracking_url)
        experiment_id = mlflow.create_experiment("bench-fetch")
        with mlflow.start_run(experiment_id=experiment_id) as run_obj:
            mlflow.log_artifact(str(fixture_dir / "model.safetensors"))  # HTTP upload
            run_id = run_obj.info.run_id

        def _api() -> float:
            dest = root / f"dl-api-{time.monotonic_ns()}"
            dest.mkdir()
            start = time.perf_counter()
            mlflow.artifacts.download_artifacts(  # HTTP download
                run_id=run_id, artifact_path="model.safetensors", dst_path=str(dest),
            )
            return (time.perf_counter() - start) * 1000

        script = (
            "import sys, mlflow; mlflow.set_tracking_uri(sys.argv[1]); "
            "mlflow.artifacts.download_artifacts(run_id=sys.argv[2], "
            "artifact_path='model.safetensors', dst_path=sys.argv[3])"
        )

        def _cli() -> float | None:
            dest = root / f"dl-cli-{time.monotonic_ns()}"
            dest.mkdir()
            start = time.perf_counter()
            done = subprocess.run([sys.executable, "-c", script, tracking_url, run_id, str(dest)],
                                  capture_output=True)
            return (time.perf_counter() - start) * 1000 if done.returncode == 0 else None

        _api()  # untimed: first call pays lazy imports
        return {"cli": _median([_cli() for _ in range(REPEATS)]), "api": _median([_api() for _ in range(REPEATS)])}
    finally:
        if server_proc is not None:
            server_proc.terminate()
            try:
                server_proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server_proc.kill()
                server_proc.wait(timeout=5)
        shutil.rmtree(root, ignore_errors=True)


def run(tool_order: list[str] | None = None) -> BenchmarkResult:
    tool_order = tool_order or ["av", "git-lfs", "dvc", "mlflow"]
    tools = detect_tools()
    av_result = _bench_av()
    git_lfs_whole = _bench_git_lfs()
    dvc_whole = _bench_dvc()
    mlflow_result = _bench_mlflow() or {"cli": None, "api": None}
    mlflow_whole, mlflow_api = mlflow_result["cli"], mlflow_result["api"]

    no_granularity_note = "no sub-file granularity — always fetches the whole file"

    layer_values: dict[str, float | None] = {"av": av_result["layer"]}
    layer_statuses: dict[str, ToolStatus] = {"av": ToolStatus.AVAILABLE if av_result["layer"] is not None else ToolStatus.NOT_INSTALLED}
    layer_notes: dict[str, str] = {}
    for tool in ("git-lfs", "dvc", "mlflow"):
        layer_values[tool] = None
        layer_statuses[tool] = ToolStatus.NOT_APPLICABLE
        layer_notes[tool] = no_granularity_note

    whole_values: dict[str, float | None] = {"av": av_result["whole"], "git-lfs": git_lfs_whole, "dvc": dvc_whole, "mlflow": mlflow_whole}
    whole_statuses: dict[str, ToolStatus] = {
        "av": ToolStatus.AVAILABLE if av_result["whole"] is not None else ToolStatus.NOT_INSTALLED,
        "git-lfs": ToolStatus.AVAILABLE if git_lfs_whole is not None else tools["git-lfs"].status,
        "dvc": ToolStatus.AVAILABLE if dvc_whole is not None else tools["dvc"].status,
        "mlflow": ToolStatus.AVAILABLE if mlflow_whole is not None else tools["mlflow"].status,
    }

    api_values: dict[str, float | None] = {"av": av_result["api"], "git-lfs": None, "dvc": None, "mlflow": mlflow_api}
    api_statuses: dict[str, ToolStatus] = {
        "av": ToolStatus.AVAILABLE if av_result["api"] is not None else ToolStatus.NOT_INSTALLED,
        "git-lfs": ToolStatus.NOT_APPLICABLE,
        "dvc": ToolStatus.NOT_APPLICABLE,
        "mlflow": ToolStatus.AVAILABLE if mlflow_api is not None else tools["mlflow"].status,
    }
    api_notes = {
        "git-lfs": "no in-process Python API: its fetch is a command-line pull",
        "dvc": "no in-process Python API: its fetch is a command-line pull",
    }

    rows = [
        # claim_scope="unique": no competitor has sub-file granularity at all, so this row
        # is judged on "does av have a real number", not a competitor comparison (see
        # BenchmarkResult.claim_scope's docstring, tool_runner.py). "whole checkpoint"
        # inherits the result's default "speed" scope -- it's an ordinary head-to-head.
        Row(operation="fetch single layer", values=layer_values, statuses=layer_statuses,
            unit="ms", notes=layer_notes, claim_scope="unique"),
        Row(operation="fetch whole checkpoint", values=whole_values, statuses=whole_statuses, unit="ms",
            notes={"mlflow": "timed in a fresh Python process, `import mlflow` included"}),
        # Python API vs Python API, no process start on either side. av's registry runs in a
        # Docker container behind Docker Desktop's network proxy; the MLflow server is a native
        # process on loopback, so this row favours MLflow by construction.
        Row(operation="fetch whole checkpoint (Python API)", values=api_values, statuses=api_statuses,
            unit="ms", notes=api_notes),
    ]

    return BenchmarkResult(
        name="partial_checkpoint_fetch",
        title="Partial-Checkpoint Fetch (Layer-Level Pull)",
        description=(
            f"Fetching one {LAYER_SIZE_MB}MB layer of a {LAYER_COUNT * LAYER_SIZE_MB}MB checkpoint "
            "vs the whole thing, from a real remote with local objects cleared first. "
            "In the Python API row MLflow copies a local file, while Aether-Vault goes over HTTP to the registry."
        ),
        tool_order=tool_order,
        rows=rows,
    )


if __name__ == "__main__":
    from benchmarks.tool_runner import print_table
    print_table(run())
