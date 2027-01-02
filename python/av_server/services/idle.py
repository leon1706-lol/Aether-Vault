"""How long nobody but the desktop app has used the registry: the app may stop an idle local one. Its own requests and
health probes are not use."""
from __future__ import annotations

import time

_APP_ORIGINS = {"tauri://localhost", "http://tauri.localhost", "https://tauri.localhost"}
_last_other_request = time.monotonic()


def note_request(path: str, origin: str | None, now: float) -> None:
    global _last_other_request
    if path not in ("/api/health", "/api/ready", "/metrics") and origin not in _APP_ORIGINS:
        _last_other_request = now


def others_idle_seconds() -> int:
    return int(time.monotonic() - _last_other_request)
