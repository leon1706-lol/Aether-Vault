"""Storage to GPU without the detour through processor memory (NVIDIA cuFile through `kvikio`, Linux, opt-in). Only for plain
local files: a mounted or committed version is verified on the processor first and takes the normal path."""
from __future__ import annotations

import sys
import warnings
from pathlib import Path
from typing import Any

from av_driver.accel import loader
from av_driver.errors import DriverError


def available() -> str:
    """Empty when it can be used, otherwise why not."""
    if not sys.platform.startswith("linux"):
        return "direct storage access is available on Linux only"
    if loader._torch() is None:
        return "it needs PyTorch"
    try:
        import kvikio  # noqa: F401
    except ImportError:
        return "it needs the kvikio package (NVIDIA cuFile)"
    return ""


def load(path: str | Path, device: str = "cuda:0", names: list[str] | None = None) -> dict[str, Any]:
    """name -> PyTorch tensor. Falls back to `load_safetensors`, with a warning, when direct access is not available."""
    why = available()
    if why or not device.startswith("cuda"):
        warnings.warn(f"loading the normal way: {why or 'only NVIDIA cards read directly'}", stacklevel=2)
        return loader.load_safetensors(path, device, names)
    import kvikio

    torch = loader._torch()
    model = loader.open_model(path)
    wanted = loader._selected(model, names)
    offsets = loader.file_offsets(Path(path))
    out: dict[str, Any] = {}
    with kvikio.CuFile(str(path), "r") as source:
        pending = []
        for name in wanted:
            dtype, shape, size = model.tensors[name]
            out[name] = torch.empty(shape, dtype=getattr(torch, loader.TORCH_TYPES[dtype]), device=device)
            if size:
                pending.append((name, size, source.pread(out[name], size=size, file_offset=offsets[name])))
        for name, size, future in pending:
            if future.get() != size:
                raise DriverError("integrity_failed", f"'{path}' is shorter than its header says")
    return out
