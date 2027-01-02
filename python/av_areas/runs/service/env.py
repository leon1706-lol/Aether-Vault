"""Environment snapshots and the recipes that rebuild them. Recipe-exact, not bit-exact: the interpreter, the package
pins that matter and the seeds, kept in `.av/env_snapshot.json` and uploaded like any object."""
from __future__ import annotations

import datetime
import json
import os
import platform as _platform
import re
import sys
from pathlib import Path

from av_core.errors import AVError
from av_engine import remote
from av_engine.envsnapshot import canonical_env_bytes, env_snapshot_file, env_snapshot_id, load_env_snapshot
from av_engine.fsutil import atomic_write_text

from .. import contracts

# Curated pins: the packages that dominate training reproducibility in practice.
_CURATED = ["torch", "torchvision", "lightning", "pytorch_lightning", "transformers",
            "datasets", "numpy", "pandas", "safetensors", "scikit-learn", "mlflow",
            "aether-vault-lite", "aether-vault"]

# Env vars captured into the HASHED `env.env_vars` (they change training behavior, so
# they're part of identity) — overridable via AV_ENV_CAPTURE_VARS (comma-separated).
_DEFAULT_CAPTURE_VARS = [
    "CUDA_VISIBLE_DEVICES", "PYTORCH_CUDA_ALLOC_CONF", "OMP_NUM_THREADS",
    "TOKENIZERS_PARALLELISM", "HF_HOME", "TORCH_HOME",
]


def _capture_var_names() -> list[str]:
    raw = os.environ.get("AV_ENV_CAPTURE_VARS")
    if raw:
        return [v.strip() for v in raw.split(",") if v.strip()]
    return list(_DEFAULT_CAPTURE_VARS)


def _gpu_and_cuda_info() -> dict:
    """Best-effort GPU/driver/CUDA-toolkit introspection — every probe is wrapped so a
    missing nvidia-smi/nvcc/torch (the overwhelmingly common non-GPU-machine case) never
    fails the capture; it just leaves these fields None/empty."""
    import re
    import subprocess

    names: list[str] = []
    driver_version = None
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=5,
        )
        if out.returncode == 0:
            for line in out.stdout.strip().splitlines():
                parts = [p.strip() for p in line.split(",")]
                if parts and parts[0]:
                    names.append(parts[0])
                    if len(parts) > 1 and parts[1]:
                        driver_version = parts[1]
    except Exception:
        pass

    if not names:
        try:
            import torch  # type: ignore

            if torch.cuda.is_available():
                names = [torch.cuda.get_device_name(i) for i in range(torch.cuda.device_count())]
        except Exception:
            pass

    cuda_toolkit_version = None
    try:
        out = subprocess.run(["nvcc", "--version"], capture_output=True, text=True, timeout=5)
        if out.returncode == 0:
            m = re.search(r"release (\d+\.\d+)", out.stdout)
            if m:
                cuda_toolkit_version = m.group(1)
    except Exception:
        pass
    if cuda_toolkit_version is None:
        try:
            import torch  # type: ignore

            cuda_toolkit_version = getattr(torch.version, "cuda", None)
        except Exception:
            pass

    return {
        "gpu_names": names,
        "driver_version": driver_version,
        "device_count": len(names),
        "cuda_toolkit_version": cuda_toolkit_version,
    }


def _safe_hostname() -> str | None:
    try:
        import socket

        return socket.gethostname()
    except Exception:
        return None


def _collect(full: bool) -> dict:
    from importlib.metadata import version

    def v(name: str) -> str | None:
        try:
            return version(name)
        except Exception:
            return None

    seeds: dict = {}
    for var in ("SEED", "RANDOM_SEED", "PL_GLOBAL_SEED", "PYTHONHASHSEED"):
        if os.environ.get(var):
            seeds[var] = os.environ[var]
    try:  # best-effort torch seed introspection (never fatal)
        import torch  # type: ignore

        if hasattr(torch, "initial_seed"):
            seeds["torch_initial_seed"] = str(torch.initial_seed())
    except Exception:
        pass

    pins = {name: ver for name in _CURATED if (ver := v(name))}
    gpu = _gpu_and_cuda_info()
    env_vars = {name: os.environ[name] for name in _capture_var_names() if name in os.environ}

    # snapshot_version 2 splits HASHED identity (`env`, reproducibility-relevant) from
    # unhashed OBSERVED context (`observed`, machine-specific) — see
    # core.py::canonical_env_bytes. Top-level flat fields stay for backward compatibility.
    snap: dict = {
        "snapshot_version": 2,
        "captured_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "cuda_visible_devices": os.environ.get("CUDA_VISIBLE_DEVICES"),
        "seeds": seeds,
        "pins": pins,
        "env": {
            "python": sys.version.split()[0],
            "os_family": _platform.system(),
            "pins": pins,
            "seeds": seeds,
            "cuda_toolkit_version": gpu["cuda_toolkit_version"],
            "env_vars": env_vars,
        },
        "observed": {
            "gpu_names": gpu["gpu_names"],
            "driver_version": gpu["driver_version"],
            "device_count": gpu["device_count"],
            "hostname": _safe_hostname(),
            "conda_env": os.environ.get("CONDA_DEFAULT_ENV"),
            "interpreter": {
                "executable": sys.executable,
                "prefix": sys.prefix,
                "base_prefix": getattr(sys, "base_prefix", sys.prefix),
                "conda_prefix": os.environ.get("CONDA_PREFIX"),
            },
        },
    }
    try:
        from av_areas.runs.service.repro_state import precision_facts

        snap["precision"] = precision_facts()  # unhashed context: numerics switches + determinism env vars
    except Exception:
        pass
    if full:
        try:
            from importlib.metadata import distributions

            snap["freeze"] = sorted(f"{d.metadata['Name']}=={d.version}"
                                    for d in distributions() if d.metadata.get("Name"))
        except Exception:
            pass
    return snap


def _store_snapshot_object(repo_root: Path, snap: dict) -> str:
    """Writes the snapshot into the local CAS under its canonical hash. Returns the id.
    The CAS object holds the canonical (compact, timestamp-stripped) bytes so any clone
    can re-derive the same id; the human-readable file stays at .av/env_snapshot.json."""
    sid = env_snapshot_id(snap)
    obj_path = repo_root / ".av" / "objects" / sid[:2] / sid[2:]
    if not obj_path.exists():
        obj_path.parent.mkdir(parents=True, exist_ok=True)
        obj_path.write_bytes(canonical_env_bytes(snap))
    return sid


def _link_run_state(repo_root: Path, sid: str) -> bool:
    """Records the snapshot id on an ACTIVE run's local state so `av run start`-style
    payloads carry it (the server back-fills run.env_snapshot_id on first linked commit)."""
    state_path = repo_root / ".av" / "run.json"
    if not state_path.exists():
        return False
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(state, dict):
        return False
    existing = state.get("env_snapshot_id")
    if existing == sid:
        return True
    state["env_snapshot_id"] = sid
    atomic_write_text(state_path, json.dumps(state))
    return True


def fetch_snapshot_by_id(repo_root: Path, client, sid: str) -> dict | None:
    """Loads a snapshot object by id — local CAS first, then the registry. Downloaded
    snapshots land in the local CAS so repeat replays work offline afterward."""
    obj_path = repo_root / ".av" / "objects" / sid[:2] / sid[2:]
    if obj_path.exists():
        try:
            snap = json.loads(obj_path.read_text(encoding="utf-8"))
            if isinstance(snap, dict):
                return snap
        except (OSError, ValueError):
            pass
    if client is None or not client.server_available():
        return None
    try:
        resp = remote.send(client, "get", f"/api/objects/{sid}", timeout=60)
        if resp.status_code != 200:
            return None
        snap = json.loads(resp.content.decode("utf-8"))
    except Exception:
        return None
    if not isinstance(snap, dict) or env_snapshot_id(snap) != sid:
        return None  # corrupt or mis-labeled object: refuse rather than guess
    obj_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(obj_path, json.dumps(snap, indent=2, sort_keys=True))
    return snap


def resolve_replay_target(repo_root: Path, target: str | None):
    """Resolves `target` to (snapshot_dict, source_description).

    Target forms:
      - None           → this repo's .av/env_snapshot.json (as always)
      - <run-id>       → GET /api/runs/<id> → its env_snapshot_id → fetch object
      - <commit-hash>  → local commit file or registry → payload's env_snapshot_id
      - <snapshot-id>  → direct object fetch by canonical hash
    """
    client = None
    try:
        client = remote.registry(repo_root)
    except Exception:
        client = None

    def _by_sid(sid: str) -> dict | None:
        return fetch_snapshot_by_id(repo_root, client, sid)

    if target is None:
        loaded = load_env_snapshot(repo_root)
        return (loaded[1], "local") if loaded else (None, None)

    # Run id (UUID-ish, contains dashes) or commit/snapshot hash (64 hex chars).
    if "-" in target:
        if client is None or not client.server_available():
            return None, None
        try:
            resp = remote.send(client, "get", f"/api/runs/{target}", timeout=30)
            sid = resp.json().get("env_snapshot_id") if resp.status_code == 200 else None
        except Exception:
            return None, None
        if not sid:
            return None, None
        return _by_sid(sid), f"run {target}"

    # Commit hash: prefer local history, fall back to the registry.
    from av_engine.handoff import load_commit

    commit = load_commit(repo_root, target)
    sid = (commit or {}).get("env_snapshot_id")
    if sid:
        snap = _by_sid(sid)
        if snap is not None:
            return snap, f"commit {target[:12]}"

    # Snapshot id itself?
    snap = _by_sid(target)
    if snap is not None:
        return snap, "snapshot id"
    return None, None


# The CUDA base tags this project's CI/Docker images actually build against (see
# development/infrastructure.md) — --cuda TAG outside this set still generates a
# Dockerfile, just with an "unverified combination" warning.
_VALIDATED_CUDA_TAGS = {
    "12.1.0", "12.1.1", "12.4.1", "12.6.2", "12.8.0",
}


def render_recipe(snap: dict, dockerfile: bool, cuda_tag: str | None = None) -> str:
    """Pure renderer shared by all replay paths (and the golden fixture test). `cuda_tag`
    switches the Dockerfile base to an nvidia/cuda runtime image instead of python:slim,
    using a multi-stage build with a non-root user."""
    pins = pins_of(snap)
    py_version = snap.get("python", "3.12")
    if dockerfile:
        if cuda_tag:
            builder_base = f"nvidia/cuda:{cuda_tag}-runtime-ubuntu22.04"
            runtime_base = builder_base
            py_install = (
                f"RUN apt-get update && apt-get install -y --no-install-recommends "
                f"python{py_version.rsplit('.', 1)[0]} python3-pip python3-venv && \\\n"
                "    rm -rf /var/lib/apt/lists/*\n"
            )
        else:
            builder_base = f"python:{py_version}-slim"
            runtime_base = builder_base
            py_install = ""
        pip_lines = "\n".join(f"RUN /opt/venv/bin/pip install --no-cache-dir {pin}" for pin in pins)
        recipe = (
            "# syntax=docker/dockerfile:1\n"
            "# Recipe-exact reproduction of a captured training environment (av env replay "
            "--dockerfile).\n"
            f"# Adjust the CUDA tag ({cuda_tag or '(none — CPU base)'}) to match your drivers "
            "if this drifts.\n\n"
            f"FROM {builder_base} AS builder\n"
            + py_install +
            "RUN python3 -m venv /opt/venv\n"
            f"{pip_lines}\n\n"
            f"FROM {runtime_base}\n"
            + py_install +
            "RUN useradd --create-home --shell /bin/bash av\n"
            "COPY --from=builder /opt/venv /opt/venv\n"
            "ENV PATH=\"/opt/venv/bin:$PATH\"\n"
            "USER av\n"
            "WORKDIR /workspace\n\n"
            "# Data & weights come from Aether itself:\n"
            "#   av clone <project> --remote-url <registry>\n"
            "#   av checkout <commit>\n"
            f"# Seeds / CUDA_VISIBLE_DEVICES at capture time:\n"
            f"#   CUDA_VISIBLE_DEVICES={snap.get('cuda_visible_devices')}\n"
        )
    else:
        install_block = "\n".join(f"  pip install {pin}" for pin in pins)
        recipe = (
            f"python=={py_version}\n"
            f"CUDA_VISIBLE_DEVICES={snap.get('cuda_visible_devices')}\n"
            "packages:\n" + install_block
        )
    return recipe


def _resolve_pip_invocation(repo_root: Path, snapshot_id: str | None, target_venv: str | None,
                            conda_env: str | None, into_current: bool, say=lambda text: None):
    """Where --execute actually installs. Returns (argv_prefix, description). Clean-venv
    is the default: creates/reuses `.av/replay-venv/<snapshot_id>/` rather than installing
    into the interpreter running `av` itself; --into-current is the explicit opt-out.
    Uses `sys.executable -m pip`, never a bare `pip`, to avoid an interpreter mismatch."""
    import shutil

    if conda_env:
        if shutil.which("conda") is None:
            raise AVError("validation", "--conda-env was given but `conda` is not on PATH — install/activate "
                                        "conda first, or use --target-venv instead.")
        return ["conda", "run", "-n", conda_env, "python", "-m", "pip"], f"conda env '{conda_env}'"
    if target_venv:
        venv_path = Path(target_venv)
        if not venv_path.exists():
            import venv as _venv_mod

            say(f"Creating venv at {venv_path}...")
            _venv_mod.create(venv_path, with_pip=True)
        py = venv_path / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        activate = (venv_path / "Scripts" / "activate") if os.name == "nt" else \
            (venv_path / "bin" / "activate")
        return [str(py), "-m", "pip"], f"venv at {venv_path} (activate: {activate})"
    if into_current:
        return [sys.executable, "-m", "pip"], f"the running interpreter ({sys.executable})"
    # Default: a clean venv scoped to this snapshot, reused on a re-run instead of
    # rebuilt every time.
    default_venv = repo_root / ".av" / "replay-venv" / (snapshot_id or "default")
    if not default_venv.exists():
        import venv as _venv_mod

        say(f"Creating venv at {default_venv}...")
        _venv_mod.create(default_venv, with_pip=True)
    py = default_venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    activate = (default_venv / "Scripts" / "activate") if os.name == "nt" else \
        (default_venv / "bin" / "activate")
    return [str(py), "-m", "pip"], f"venv at {default_venv} (activate: {activate})"


def _validate_pins(pins: list[str]) -> list[dict]:
    """Resolves each pin via `pip install --dry-run` (real dependency resolution against
    PyPI, nothing written to disk) — answers "can this recipe resolve?" without installing."""
    import subprocess

    results = []
    for pin in pins:
        try:
            out = subprocess.run(
                [sys.executable, "-m", "pip", "install", "--dry-run", "--ignore-installed",
                 "--quiet", pin],
                capture_output=True, text=True, timeout=60,
            )
            if out.returncode == 0:
                status, detail = "resolvable", None
            else:
                combined = (out.stdout + out.stderr).strip()
                if "No matching distribution" in combined or "Could not find a version" in combined:
                    status = "version-not-found"
                else:
                    status = "unknown"
                detail = combined.splitlines()[-1] if combined else None
        except FileNotFoundError:
            status, detail = "unknown", "pip not found"
        except Exception as exc:
            status, detail = "unknown", str(exc)
        results.append({"pin": pin, "status": status, "detail": detail})
    return results


#: A package name, optional extras and one exact version. A snapshot can come from somebody else: anything else could be
#: a pip option, or shell text inside the Dockerfile that the recipe writes.
_PIN = re.compile(r"[A-Za-z0-9][\w.-]*(\[[\w.,-]+\])?(==[\w.!+*-]+)?")


def _plain(pins) -> list[str]:
    for pin in pins:
        if not isinstance(pin, str) or not _PIN.fullmatch(pin):
            raise AVError("validation", f"The snapshot holds a pin that is not a plain package version: {pin!r}. "
                                        "Nothing was rendered or installed.")
    return list(pins)


def pins_of(snap: dict) -> list[str]:
    """The packages of a snapshot, as checked `name==version` requirements."""
    return _plain(snap.get("freeze") or [f"{k}=={v}" for k, v in (snap.get("pins") or {}).items()])


def snapshot(request: contracts.SnapshotEnv, context) -> dict:
    repo_root = context.root
    snap = _collect(request.full)
    out = env_snapshot_file(repo_root)
    atomic_write_text(out, json.dumps(snap, indent=2, sort_keys=True))
    sid = _store_snapshot_object(repo_root, snap)
    return {"path": str(out), "id": sid, "pins": snap["pins"], "full": bool(snap.get("freeze")),
            "linked_to_active_run": _link_run_state(repo_root, sid)}


def replay(request: contracts.ReplayRecipe, context) -> dict:
    """The recipe for a run, a commit or a snapshot; with `validate`, every pin is resolved first."""
    snap, source = resolve_replay_target(context.root, request.target)
    if snap is None:
        raise AVError("validation", "No snapshot found — `av env snapshot` first, or pass a run/commit whose "
                                    "environment was captured and pushed.")
    recipe = render_recipe(snap, request.dockerfile, cuda_tag=request.cuda_tag)
    result = {"recipe": recipe, "snapshot": snap, "source": source or "local"}
    if request.validate:
        checked = _validate_pins(pins_of(snap))
        if any(row["status"] != "resolvable" for row in checked):
            raise AVError("validation", "One or more pins failed to resolve — see the per-pin table above (or "
                                        "error.data.validation in JSON mode).", {"validation": checked})
        result["validation"] = checked
    return result


def install(request: contracts.InstallRecipe, context) -> dict:
    """pip into the chosen place. `context.extra` may hold `say` (progress) and `confirm(count, place) -> bool`."""
    import subprocess

    if not request.pins:
        raise AVError("validation", "Nothing to install — snapshot has no pins.")
    pins = _plain(request.pins)
    say = context.extra.get("say") or (lambda text: None)
    prefix, description = _resolve_pip_invocation(context.root, request.snapshot_id, request.target_venv,
                                                  request.conda_env, request.into_current, say)
    confirm = context.extra.get("confirm")
    if confirm and not confirm(len(request.pins), description):
        return {"executed": False, "execute_target": description}
    for pin in pins:
        # no shell, and `_plain` let through nothing pip could read as an option
        if subprocess.call(prefix + ["install", pin]) != 0:  # nosemgrep: python.django.security.injection.command.subprocess-injection.subprocess-injection
            raise AVError("validation", f"pip install failed for: {pin} (target: {description})")
    return {"executed": True, "execute_target": description}
