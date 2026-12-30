"""The Plugin Store client: the signed index, installing, and running plugins from others in their own process."""
from __future__ import annotations


class PluginRefused(Exception):
    """A plugin or index was refused: signature, trust, permission or compatibility (exit code 31)."""

    def __init__(self, message: str, *, reason: str, next_step: str = "") -> None:
        super().__init__(message)
        self.message, self.reason, self.next_step = message, reason, next_step
