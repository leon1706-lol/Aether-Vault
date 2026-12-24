"""Which graphics cards this machine has and which parts of the accelerator work on them. A failure means "not available",
with the reason, never an error."""
from __future__ import annotations

from typing import Any

from av_driver.accel import backend
from av_driver.errors import DriverError


def open_card(kind: str) -> backend.Session:
    if kind == "cuda":
        from av_driver.accel.cuda import CudaSession

        return CudaSession(0)
    from av_driver.accel.hip import HipSession

    return HipSession(0)


def card(kind: str) -> dict[str, Any]:
    """{"available", "reason", "devices", "loading", "kernels"} for "cuda" or "hip"."""
    try:
        session = open_card(kind)
    except (DriverError, AttributeError) as error:
        return {"available": False, "reason": str(error), "devices": [], "loading": False, "kernels": False}
    out: dict[str, Any] = {"available": True, "reason": "", "loading": True, "kernels": True,
                           "devices": [{"name": session.device.name, "total_mb": session.device.total_bytes >> 20,
                                        "free_mb": session.device.free_bytes >> 20}]}
    try:  # one real kernel on a few bytes: it must give the processor's answer
        source, found = session.alloc(8), session.alloc(4)
        session.write(source, b"accel ok")
        session.write(found, bytes(4))
        session.launch("av_compare", [("p", source), ("p", source), ("u64", 8), ("p", found)], 8)
        if session.copy_out(found, 4) != bytes(4):
            raise DriverError("integrity_failed", "the self-test gave a wrong answer")
        session.free(source)
        session.free(found)
    except (DriverError, AttributeError) as error:
        out.update(kernels=False, reason=f"kernels do not run, the processor does that work: {error}")
    finally:
        session.close()
    return out


def cards() -> dict[str, dict[str, Any]]:
    return {kind: card(kind) for kind in ("cuda", "hip")}
