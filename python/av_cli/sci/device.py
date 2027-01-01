"""Which device numeric work runs on. GPU use is opt-in: `--device cpu|cuda|auto`, defaulting to
the active performance profile's `device` (cpu unless the workstation profile is set)."""
from __future__ import annotations

from .formats import SciError

_cuda: dict[str, bool] = {}


def cuda_usable() -> bool:
    """torch is installed and sees a CUDA device (answered once per process)."""
    if "v" not in _cuda:
        try:
            import torch

            _cuda["v"] = bool(torch.cuda.is_available())
        except Exception:
            _cuda["v"] = False
    return _cuda["v"]


def resolve(device: str | None) -> str:
    """`cpu` or `cuda` for a requested `cpu|cuda|auto|None`. None means the profile's default;
    asking for cuda where none is usable is an error, `auto` quietly falls back to cpu."""
    if device is None:
        from av_engine import perfprofile

        device = perfprofile.profile_value("device", "cpu")
    device = str(device).lower()
    if device == "auto":
        return "cuda" if cuda_usable() else "cpu"
    if device == "cuda":
        if not cuda_usable():
            raise SciError("--device cuda: torch with a CUDA device is not available here (try --device auto)")
        return "cuda"
    if device != "cpu":
        raise SciError(f"unknown device {device!r}: choose cpu, cuda or auto")
    return "cpu"
