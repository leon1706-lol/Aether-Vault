"""Storage to GPU without the detour through processor memory (Linux, opt-in): NVIDIA cuFile through `kvikio`, AMD through
`hipfile` (an early preview). Only for plain local files: a mounted or committed version is verified on the processor first and
takes the normal path."""
from __future__ import annotations

import sys
import warnings
from pathlib import Path
from typing import Any

from av_driver.accel import hipfile, loader
from av_driver.errors import DriverError


def available() -> str:
    """Empty when it can be used, otherwise why not."""
    if not sys.platform.startswith("linux"):
        return "direct storage access is available on Linux only"
    torch = loader._torch()
    if torch is None:
        return "it needs PyTorch"
    if _amd(torch):
        return "" if hipfile.load_library() is not None else "it needs AMD's hipFile library (libhipfile)"
    try:
        import kvikio  # noqa: F401
    except ImportError:
        return "it needs the kvikio package (NVIDIA cuFile)"
    return ""


def _amd(torch: Any) -> bool:
    return bool(getattr(getattr(torch, "version", None), "hip", None))  # a ROCm build of PyTorch calls its cards "cuda"


def load(path: str | Path, device: str = "cuda:0", names: list[str] | None = None) -> dict[str, Any]:
    """name -> PyTorch tensor. Falls back to `load_safetensors`, with a warning, when direct access is not available."""
    why = available()
    if not why and device.startswith("hip") and not _amd(loader._torch()):
        why = "this PyTorch is not built for AMD cards"
    if why or device.partition(":")[0] not in ("cuda", "hip"):
        warnings.warn(f"loading the normal way: {why or 'only graphics cards read directly'}", stacklevel=2)
        return loader.load_safetensors(path, device, names)
    torch = loader._torch()
    model = loader.open_model(path)
    wanted = loader._selected(model, names)
    offsets = loader.file_offsets(Path(path))
    out: dict[str, Any] = {}
    if _amd(torch):
        library, on_torch = hipfile.load_library(), "cuda" + device[len(device.partition(":")[0]):]
        try:
            with hipfile.HipFile(path, library) as direct_file:
                for name in wanted:
                    dtype, shape, size = model.tensors[name]
                    out[name] = torch.empty(shape, dtype=getattr(torch, loader.TORCH_TYPES[dtype]), device=on_torch)
                    if size:
                        direct_file.read(out[name].data_ptr(), size, offsets[name])
        except DriverError as error:
            if error.reason == "integrity_failed":
                raise
            warnings.warn(f"loading the normal way: {error}", stacklevel=2)
            return loader.load_safetensors(path, on_torch, names)
        return out
    import kvikio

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
