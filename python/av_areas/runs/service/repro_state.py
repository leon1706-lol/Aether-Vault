"""Reproducibility capture (V1.8.0): RNG states and numerics switches that decide whether a rerun
matches. numpy and torch are touched only if installed, never required."""
from __future__ import annotations

import base64
import datetime
import json
import os
import random
import sys
from pathlib import Path

STATE_ENV = "AV_REPRO_STATE"
_ENV_VARS = ("CUBLAS_WORKSPACE_CONFIG", "PYTHONHASHSEED", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "CUDA_VISIBLE_DEVICES",
             "TORCH_USE_CUDA_DSA", "NVIDIA_TF32_OVERRIDE")


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"))


def _torch():
    try:
        import torch
    except ImportError:
        return None
    return torch


def precision_facts() -> dict:
    """The numerics switches and env vars (no RNG state): what `av env snapshot` records."""
    facts: dict = {"env": {name: os.environ[name] for name in _ENV_VARS if name in os.environ}}
    torch = _torch()
    if torch is not None:
        facts["torch"] = {
            "version": torch.__version__,
            "default_dtype": str(torch.get_default_dtype()),
            "float32_matmul_precision": torch.get_float32_matmul_precision(),
            "deterministic_algorithms": bool(torch.are_deterministic_algorithms_enabled()),
            "cudnn_deterministic": bool(torch.backends.cudnn.deterministic),
            "cudnn_benchmark": bool(torch.backends.cudnn.benchmark),
            "cudnn_allow_tf32": bool(torch.backends.cudnn.allow_tf32),
            "matmul_allow_tf32": bool(torch.backends.cuda.matmul.allow_tf32),
            "cpu_autocast": bool(torch.is_autocast_enabled("cpu")) if _accepts_device(torch) else None,
            "cuda_autocast": bool(torch.is_autocast_enabled("cuda")) if _accepts_device(torch) else None,
        }
    return facts


def _accepts_device(torch) -> bool:
    try:
        torch.is_autocast_enabled("cpu")
        return True
    except TypeError:
        return False


def capture(path: str | Path | None = None) -> dict:
    """Snapshot of RNG states and numerics settings. Writes JSON to `path` when given."""
    version, internal, gauss = random.getstate()
    state: dict = {"version": 1, "captured_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                   "python": sys.version.split()[0], "python_random": {"version": version, "state": list(internal), "gauss": gauss},
                   **precision_facts()}
    try:
        import numpy as np

        kind, keys, pos, has_gauss, cached = np.random.get_state()
        state["numpy_random"] = {"kind": kind, "keys": _b64(keys.astype("<u4").tobytes()), "pos": int(pos),
                                 "has_gauss": int(has_gauss), "cached_gaussian": float(cached)}
    except ImportError:
        pass
    torch = _torch()
    if torch is not None:
        state["torch_random"] = {"cpu": _b64(torch.get_rng_state().numpy().tobytes())}
        if torch.cuda.is_available() and torch.cuda.is_initialized():
            state["torch_random"]["cuda"] = [_b64(s.numpy().tobytes()) for s in torch.cuda.get_rng_state_all()]
    if path is not None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8", newline="\n")
    return state


def restore(state: dict | str | Path) -> dict:
    """Put a captured state back. Returns what was restored; unavailable libraries are skipped."""
    if not isinstance(state, dict):
        state = json.loads(Path(state).read_text(encoding="utf-8"))
    restored: list[str] = []
    py = state.get("python_random")
    if py:
        random.setstate((py["version"], tuple(py["state"]), py["gauss"]))
        restored.append("python")
    np_state = state.get("numpy_random")
    if np_state:
        try:
            import numpy as np

            keys = np.frombuffer(_unb64(np_state["keys"]), dtype="<u4").copy()
            np.random.set_state((np_state["kind"], keys, np_state["pos"], np_state["has_gauss"], np_state["cached_gaussian"]))
            restored.append("numpy")
        except ImportError:
            pass
    torch = _torch()
    saved = state.get("torch")
    if torch is not None and saved:
        import numpy as np

        torch.set_default_dtype(getattr(torch, saved["default_dtype"].split(".")[-1]))
        torch.set_float32_matmul_precision(saved["float32_matmul_precision"])
        torch.use_deterministic_algorithms(saved["deterministic_algorithms"])
        torch.backends.cudnn.deterministic = saved["cudnn_deterministic"]
        torch.backends.cudnn.benchmark = saved["cudnn_benchmark"]
        torch.backends.cudnn.allow_tf32 = saved["cudnn_allow_tf32"]
        torch.backends.cuda.matmul.allow_tf32 = saved["matmul_allow_tf32"]
        restored.append("torch-flags")
        rng = state.get("torch_random") or {}
        if rng.get("cpu"):
            torch.set_rng_state(torch.from_numpy(np.frombuffer(_unb64(rng["cpu"]), dtype="uint8").copy()))
            restored.append("torch-cpu")
        if rng.get("cuda") and torch.cuda.is_available():
            torch.cuda.set_rng_state_all([torch.from_numpy(np.frombuffer(_unb64(s), dtype="uint8").copy()) for s in rng["cuda"]])
            restored.append("torch-cuda")
    return {"restored": restored}


def restore_from_env() -> dict | None:
    """For a command started by `av repro check`: restore the state file named by AV_REPRO_STATE."""
    path = os.environ.get(STATE_ENV)
    return restore(path) if path and Path(path).is_file() else None
