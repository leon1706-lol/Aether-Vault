"""Numbers for operators, in Prometheus text form (`av driver metrics`). Off unless switched on; on 127.0.0.1 unless another
address is named, and then only with a token. No file, repository or user name ever appears."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import sys
import threading
from collections.abc import Callable, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from av_driver.core.files import atomic_write_json, driver_home
from av_driver.errors import DriverError

DEFAULT_ADDRESS = "127.0.0.1:9477"
# name -> (kind, help); the fixed set of series, none with labels taken from data
SERIES = {
    "mounts": ("gauge", "Active mounts"),
    "open_files": ("gauge", "Files programs have open in mounts"),
    "queue_jobs": ("gauge", "Transfers waiting or running"),
    "cache_bytes": ("gauge", "Bytes kept in the cache"),
    "cache_objects": ("gauge", "Objects kept in the cache"),
    "quarantined_objects": ("gauge", "Cache objects set aside because they were damaged"),
    "transfers_finished_total": ("counter", "Transfers that ended well"),
    "transfers_failed_total": ("counter", "Transfers that failed"),
    "transfers_cancelled_total": ("counter", "Transfers no reader wanted any more"),
    "transfer_retries_total": ("counter", "Transfers tried again"),
    "transfer_seconds_total": ("counter", "Seconds spent transferring"),
    "fetched_bytes_total": ("counter", "Bytes fetched"),
    "served_bytes_total": ("counter", "Bytes given to programs through mounts"),
    "cache_hits_total": ("counter", "Objects found in the cache"),
    "cache_misses_total": ("counter", "Objects that had to be fetched"),
    "verification_failures_total": ("counter", "Downloads that did not match their hash"),
    "gpu_loaded_bytes_total": ("counter", "Bytes loaded onto graphics cards"),
    "gpu_load_seconds_total": ("counter", "Seconds spent loading onto graphics cards"),
}
_gpu_lock = threading.Lock()


def render(values: Mapping[str, float]) -> str:
    lines = []
    for name, (kind, text) in SERIES.items():
        value = values.get(name, 0)
        shown = str(int(value)) if float(value).is_integer() else f"{float(value):.3f}"
        lines += [f"# HELP av_driver_{name} {text}.", f"# TYPE av_driver_{name} {kind}", f"av_driver_{name} {shown}"]
    return "\n".join(lines) + "\n"


def split_address(text: str) -> tuple[str, int]:
    host, _, port = text.rpartition(":")
    host = host.strip("[]") or "127.0.0.1"
    if not port.isdigit() or not 0 <= int(port) < 65536:
        raise DriverError("validation", f"the address is HOST:PORT, not '{text}'")
    return host, int(port)


def is_local(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def path() -> Path:
    return driver_home() / "metrics.json"


def settings() -> dict[str, Any] | None:
    """{"listen": ..., "token_hash": ... or None}, or None when off."""
    try:
        stored = json.loads(path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return stored if isinstance(stored, dict) and stored.get("version") == 1 and stored.get("listen") else None


def token_hash(token: str) -> str:
    """What `serve` compares a presented token with."""
    return _digest(token)


def switch_on(address: str = DEFAULT_ADDRESS) -> dict[str, Any]:
    """An address other than this computer gets a token, returned once."""
    host, port = split_address(address)
    token = None if is_local(host) else secrets.token_urlsafe(32)
    driver_home().mkdir(parents=True, exist_ok=True)
    atomic_write_json(path(), {"version": 1, "listen": f"{host}:{port}", "token_hash": None if token is None else _digest(token)})
    return {"listen": f"{host}:{port}", "token": token}


def switch_off() -> None:
    path().unlink(missing_ok=True)


def _digest(token: str) -> str:
    return hashlib.scrypt(token.encode(), salt=b"av-driver-metrics", n=2**10, r=8, p=1, dklen=32).hex()


class Exporter(ThreadingHTTPServer):
    allow_reuse_address = sys.platform != "win32"  # there it lets a second server listen on a port that is in use


def serve(listen: str, token_hash: str | None, values: Callable[[], Mapping[str, float]]) -> ThreadingHTTPServer:
    """Starts answering GET /metrics on its own thread; `shutdown()` and `server_close()` end it."""
    host, port = split_address(listen)
    if token_hash is None and not is_local(host):
        raise DriverError("validation", "metrics on a network address need a token")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - the name the standard library calls
            given = self.headers.get("Authorization", "")
            if token_hash is not None and not (given.startswith("Bearer ") and hmac.compare_digest(_digest(given[7:]), token_hash)):
                self.send_error(401)
                return
            if self.path != "/metrics":
                self.send_error(404)
                return
            body = render(values()).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:  # every scrape would fill the log
            pass

    try:
        server = Exporter((host, port), Handler)
    except OSError as error:
        raise DriverError("validation", f"cannot listen on {listen}: {error}") from error
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True, name="av-driver-metrics").start()
    return server


def gpu_path() -> Path:
    return driver_home() / "gpu-stats.json"


def gpu_totals() -> dict[str, float]:
    try:
        stored = json.loads(gpu_path().read_text(encoding="utf-8"))
        return {"bytes": float(stored["bytes"]), "seconds": float(stored["seconds"])}
    except (OSError, ValueError, KeyError, TypeError):
        return {"bytes": 0.0, "seconds": 0.0}


def record_gpu(amount: int, seconds: float) -> None:
    """Loads happen in the program's own process: it adds what it loaded to a small file the runtime reads."""
    if os.environ.get("AV_DRIVER_METRICS") == "off":
        return
    try:
        with _gpu_lock:
            found = gpu_totals()
            driver_home().mkdir(parents=True, exist_ok=True)
            atomic_write_json(gpu_path(), {"bytes": found["bytes"] + amount, "seconds": found["seconds"] + seconds})
    except OSError:  # counting must never break a load
        pass
