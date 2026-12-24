"""The runtime process: one per user, started by the first thing that needs it, gone when nothing does.

Run it with `python -m av_driver.core.runtime`. It never starts while the Driver is off, exits at once when it is switched
off, and exits after `AV_DRIVER_IDLE_SECONDS` (default 300) with no request and no mount."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from av_driver import driver_version
from av_driver.core import ipc, state
from av_driver.core.files import driver_home
from av_driver.errors import DriverError

IDLE_SECONDS = 300.0
TICK = 1.0


def idle_seconds() -> float:
    try:
        return max(0.2, float(os.environ["AV_DRIVER_IDLE_SECONDS"]))
    except (KeyError, ValueError):
        return IDLE_SECONDS


def pid_alive(pid: int) -> bool:
    if sys.platform == "win32":  # pragma: no cover - the combined run is on Linux; tests/driver/windows covers it on Windows
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # pragma: no cover - a live process of another user; the runtime is always the user's own
        return True
    return True


def lock_path() -> Path:
    return ipc.run_dir() / "runtime.lock"


def take_lock() -> bool:
    """Exactly one runtime wins: an exclusive create of the lock file. A lock whose process is gone is taken over."""
    ipc.run_dir().mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            handle = os.open(lock_path(), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            try:
                owner = int(lock_path().read_text(encoding="ascii").strip() or "0")
            except (OSError, ValueError):
                owner = 0
            if owner and pid_alive(owner):
                return False
            try:
                lock_path().unlink()
            except OSError:  # pragma: no cover - another starter removed it first
                pass
            continue
        with os.fdopen(handle, "w", encoding="ascii") as out:
            out.write(str(os.getpid()))
        return True
    return False  # pragma: no cover - lost the race twice in a row


class Runtime:
    def __init__(self) -> None:
        self.started = time.time()
        self.last_activity = time.time()
        self.stop = threading.Event()
        self.reason = ""
        self.server: ipc.Server | None = None
        from av_driver.fs.manager import MountManager

        self.manager = MountManager()

    def mounts(self) -> int:
        return self.manager.count()

    def touch(self) -> None:
        self.last_activity = time.time()

    def request_stop(self, reason: str) -> None:
        self.reason = self.reason or reason
        self.stop.set()

    def methods(self) -> dict[str, ipc.Method]:
        def ping(_: dict[str, Any]) -> dict[str, Any]:
            return {"pong": True, "pid": os.getpid(), "version": driver_version(), "protocol": ipc.PROTOCOL}

        def info(_: dict[str, Any]) -> dict[str, Any]:
            return {"pid": os.getpid(), "version": driver_version(), "uptime": round(time.time() - self.started, 1),
                    "mounts": self.mounts(), "modules": state.load()["modules"], "idle_after": idle_seconds()}

        def shutdown(_: dict[str, Any]) -> dict[str, Any]:
            self.request_stop("asked to stop")
            return {"stopping": True}

        def mount(params: dict[str, Any]) -> dict[str, Any]:
            return self.manager.mount(params)

        def unmount(params: dict[str, Any]) -> dict[str, Any]:
            return self.manager.unmount(str(params["target"]), discard=bool(params.get("discard")))

        def diff(params: dict[str, Any]) -> dict[str, Any]:
            return self.manager.diff(str(params["target"]))

        def commit(params: dict[str, Any]) -> dict[str, Any]:
            return self.manager.commit(str(params["target"]), str(params["message"]), params.get("branch"), bool(params.get("push")),
                                       bool(params.get("allow_open")))

        def discard(params: dict[str, Any]) -> dict[str, Any]:
            return self.manager.discard(str(params["target"]))

        def receipt(params: dict[str, Any]) -> dict[str, Any]:
            return self.manager.receipt(str(params["target"]))

        def restore(params: dict[str, Any]) -> dict[str, Any]:
            return self.manager.restore_points(str(params["target"]), str(params.get("action", "list")), int(params.get("number", 0)))

        def mounts(_: dict[str, Any]) -> dict[str, Any]:
            return {"mounts": self.manager.listing()}

        return {"ping": ipc.Method(ping, 5, True), "info": ipc.Method(info, 5, True), "shutdown": ipc.Method(shutdown, 5, False),
                "mount": ipc.Method(mount, 120, False), "unmount": ipc.Method(unmount, 60, False), "mounts": ipc.Method(mounts, 5, True),
                "diff": ipc.Method(diff, 30, False), "commit": ipc.Method(commit, 600, False), "discard": ipc.Method(discard, 30, False),
                "receipt": ipc.Method(receipt, 30, False), "restore": ipc.Method(restore, 120, False)}

    def run(self) -> int:
        if not state.may_start():
            return 0
        if not take_lock():
            return 0
        try:
            secret = ipc.load_secret(create=True)
            self.server = ipc.Server(self.methods(), secret, self.touch)
            threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True).start()
            ipc.write_endpoint(self.server.port, os.getpid(), driver_version())
            while not self.stop.wait(TICK):
                if not state.may_start():
                    self.request_stop("switched off")
                elif self.mounts() == 0 and time.time() - self.last_activity > idle_seconds():
                    self.request_stop("idle")
                self.manager.tick()
            return 0
        finally:
            self.shutdown()

    def shutdown(self) -> None:
        self.manager.unmount_all()
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
        for path in (ipc.run_dir() / "endpoint.json", lock_path()):
            try:
                path.unlink()
            except OSError:
                pass


def log_path() -> Path:
    return driver_home() / "logs" / "driver.log"


def running() -> dict[str, Any] | None:
    """The endpoint of a live runtime, or None. Looks at files and one process id; talks to nothing."""
    endpoint = ipc.read_endpoint()
    if endpoint is None or not pid_alive(int(endpoint.get("pid", 0))):
        return None
    return endpoint


def ensure_runtime(wait: float = 15.0) -> dict[str, Any]:
    """The only starter. Refuses while the Driver is off or not enabled; starts the runtime detached and waits until it answers."""
    current = state.load()
    if os.environ.get("AV_DRIVER", "").lower() == "off" or current["off"]:
        raise DriverError("switched_off", "AV Driver is switched off. Switch it on with: av driver on")
    if not state.may_start(current):
        raise DriverError("driver_required", "AV Driver is not enabled. Enable it with: av driver enable")
    if running() is None:
        spawn()
    deadline = time.time() + wait
    while time.time() < deadline:
        if running() is not None:
            try:
                with ipc.Client(timeout=5) as client:
                    return dict(client.call("ping"))
            except DriverError:
                pass
        time.sleep(0.1)
    raise DriverError("driver_required", f"the AV Driver runtime did not start; see {log_path()}")


def spawn() -> None:
    log_path().parent.mkdir(parents=True, exist_ok=True)
    log = open(log_path(), "ab")
    flags: dict[str, Any] = {}
    if sys.platform == "win32":
        flags["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED_PROCESS | NEW_PROCESS_GROUP | NO_WINDOW
    else:
        flags["start_new_session"] = True
    subprocess.Popen([sys.executable, "-m", "av_driver.core.runtime"], stdin=subprocess.DEVNULL, stdout=log, stderr=log, close_fds=True, **flags)
    log.close()


def stop_runtime(wait: float = 10.0) -> bool:
    """Ask the runtime to end and wait for it. A stale endpoint (the process is gone) is cleaned. True when one was running."""
    endpoint = running()
    if endpoint is None:
        for path in (ipc.run_dir() / "endpoint.json", lock_path()):
            try:
                path.unlink()
            except OSError:
                pass
        return False
    try:
        with ipc.Client(timeout=5) as client:
            client.call("shutdown")
    except DriverError:
        pass
    deadline = time.time() + wait
    while time.time() < deadline and pid_alive(int(endpoint["pid"])):
        time.sleep(0.1)
    return True


def main() -> int:
    return Runtime().run()


if __name__ == "__main__":
    raise SystemExit(main())
