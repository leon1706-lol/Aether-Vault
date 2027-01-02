"""This computer's identity as the server would see it."""
from __future__ import annotations

from av_engine.device import device_hashes

from .. import contracts


def identity(request: contracts.Nothing, context) -> dict:
    return device_hashes()
