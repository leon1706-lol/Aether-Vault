"""The runtime process: one per user, started by the first thing that needs it, gone when nothing does.

Run it with `python -m av_driver.core.runtime`. It never starts while the Driver is off, exits at once when it is switched
off, and exits after `AV_DRIVER_IDLE_SECONDS` (default 300) with no request and no mount."""
from __future__ import annotations

import fnmatch
import faulthandler
import logging
import mmap
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

from av_driver import driver_version
from av_driver.cache import area
from av_driver.core import ipc, metrics, state, winsession
from av_driver.core import modules as catalogue
from av_driver.core.files import driver_home, unlink_retrying
from av_driver.errors import DriverError
from av_driver.rules import agents
from av_sdk import storage

IDLE_SECONDS = 300.0
STALL_REPORT = 6.0  # the watchdog acts after eight
TICK = 1.0
QUIET_EVERY = 10.0
QUIET_IDLE = 5.0  # in quiet mode an unused runtime ends this soon after its last request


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


def _targets(record: dict[str, Any]) -> list[str]:
    """What access rules may name a mount by."""
    return [str(record.get("name") or ""), *[str(label) for label in record.get("labels") or []], str(record.get("path") or "")]


def lock_path() -> Path:
    return ipc.run_dir() / "runtime.lock"


@contextmanager
def _one_starter(path: Path) -> Iterator[None]:
    """Only one process at a time looks at the lock file and changes it: one that is just being written looks abandoned, and
    two starters taking over a dead one would otherwise each remove the other's."""
    with open(path, "a+b") as handle:
        if sys.platform == "win32":  # pragma: no cover - the combined run is on Linux; the Driver tests cover it on Windows
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX)  # given up when the file is closed
            yield


def take_lock() -> bool:
    """Exactly one runtime wins: an exclusive create of the lock file. A lock whose process is gone is taken over."""
    ipc.run_dir().mkdir(parents=True, exist_ok=True)
    with _one_starter(ipc.run_dir() / "runtime.starting"):
        return _claim_lock()


def _claim_lock() -> bool:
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


def another_runtime(pid: int) -> bool:
    """A runtime other than this process that is still alive: its mounts and files are not left over from a crash."""
    return pid > 0 and pid != os.getpid() and pid_alive(pid)


def mount_modules(spec: dict[str, Any]) -> list[str]:
    """The modules this mount needs to be switched on."""
    needed = ["fs"]
    if spec.get("mode") == "writeback":
        needed.append("writeback")
    if spec.get("source"):
        needed.append("lake")
    if spec.get("adapter") == "kernel":
        needed.append("kernel")
    return needed


class Runtime:
    def __init__(self) -> None:
        self.started = time.time()
        self.last_activity = time.time()
        self.stop = threading.Event()
        self.reason = ""
        self.server: ipc.Server | None = None
        self.heart: threading.Thread | None = None
        self.repairing: threading.Thread | None = None
        self._repair_looked = 0.0
        self.quiet, self._quiet_looked = False, 0.0
        self.exporting = threading.Lock()  # startup and a client's request may apply the settings at once
        self.exporter: ThreadingHTTPServer | None = None
        from av_driver.fs.manager import MountManager

        self.manager = MountManager()
        self.beats = Heartbeat(self.manager)
        self.services = {m.name: m.start() for m in catalogue.MODULES.values() if m.service}

    def mounts(self) -> int:
        return self.manager.count()

    def touch(self) -> None:
        self.last_activity = time.time()

    def request_stop(self, reason: str) -> None:
        if not self.reason:  # in the log, so an ending nobody asked for can be explained afterwards
            self.reason = reason
            print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} the runtime {os.getpid()} stops: {reason}", flush=True)
        self.stop.set()

    def check_quiet(self, now: float | None = None) -> None:
        """Every ten seconds: whether quiet mode began or ended."""
        now = time.time() if now is None else now
        if now - self._quiet_looked < QUIET_EVERY:
            return
        self._quiet_looked = now
        quiet = storage.quiet_mode()
        if quiet != self.quiet:
            self.quiet = quiet
            low_priority(quiet)
        self.manager.set_quiet(quiet)

    def unused(self, now: float, sharing: bool) -> bool:
        if sharing or self.mounts():
            return False
        after = QUIET_IDLE if self.quiet else idle_seconds()
        return now - self.last_activity > after

    def self_repair(self, now: float | None = None) -> None:
        """Once an hour: starts the weekly background check when the PC is idle, on mains power, and safe mode is off."""
        now = time.time() if now is None else now
        if self.quiet or now - self._repair_looked < 3600 or (self.repairing and self.repairing.is_alive()):
            return
        self._repair_looked = now
        from av_driver.core import safemode
        from av_driver.fs import repair

        if safemode.active() or not repair.due(now, self.manager.busy()):
            return
        self.repairing = threading.Thread(target=repair.run_pass, kwargs={"cancelled": self.stop.is_set}, daemon=True)
        self.repairing.start()

    def gate(self, method: str, params: dict[str, Any], token: str) -> Callable[[Any], Any]:
        """What an agent's call needs from the access rules; raises `access_denied`."""
        from av_driver.security import access

        if method in ("ping", "info"):
            return lambda result: result
        if method == "mounts":
            agent = access.who(token)
            if agent is None:
                raise DriverError("access_denied", "the agent token is not valid")

            def visible(result: Any) -> Any:
                return {"mounts": [m for m in result["mounts"] if access.allowed(agent, _targets(m), agents.READ)]}

            return visible
        if method == "mount":
            wanted = (agents.COMMIT if params.get("mode") == "writeback" else
                      agents.OVERLAY if params.get("mode") == "overlay" or params.get("checkpoints") else agents.READ)
            record: dict[str, Any] = params
            root = params.get("repo", {}).get("root")
        else:
            mounted = self.manager.record(str(params.get("target")))
            record, root = mounted, mounted.get("repo")
            wanted = (agents.COMMIT if method in ("commit", "sync", "adopt") else
                      agents.OVERLAY if method in ("discard", "restore") or (method == "unmount" and params.get("discard")) else
                      agents.READ)
        frozen = False
        if wanted > agents.READ and root and os.path.isdir(str(root)):
            frozen = storage.open_repository(str(root)).frozen()[0]
        agent = access.require(token, _targets(record), wanted, method, frozen)
        improver = access.improver_of(agent)
        if wanted > agents.READ and improver and root and os.path.isdir(str(root)):
            # an agent of an improver writes only where that improver's tool manifest lets its jobs write
            path = str(record.get("path") or "")
            if not any(fnmatch.fnmatch(path, p) for p in storage.open_repository(str(root)).writable_paths(improver)):
                raise access.refuse(agent, _targets(record), method, f": the tool manifest of improver '{improver}' does not allow it")
        return lambda result: result

    def measured(self) -> dict[str, float]:
        """Every number of `av driver metrics`."""
        found = dict(self.manager.totals())
        from av_driver import api

        cache = api.open_cache()
        try:
            kept = cache.stats()
        finally:
            cache.close()
        gpu = metrics.gpu_totals()
        found.update(cache_bytes=kept["bytes"], cache_objects=kept["objects"], quarantined_objects=kept["quarantined"],
                     gpu_loaded_bytes_total=gpu["bytes"], gpu_load_seconds_total=gpu["seconds"])
        return found

    def apply_metrics(self) -> str | None:
        """Starts or stops the metrics endpoint as the settings say; returns where it listens."""
        with self.exporting:
            if self.exporter is not None:
                self.exporter.shutdown()
                self.exporter.server_close()
                self.exporter = None
            wanted = metrics.settings()
            if wanted is None:
                return None
            self.exporter = metrics.serve(wanted["listen"], wanted.get("token_hash"), self.measured)
            return f"{wanted['listen'].rpartition(':')[0]}:{self.exporter.server_address[1]}"

    def methods(self) -> dict[str, ipc.Method]:
        def ping(_: dict[str, Any]) -> dict[str, Any]:
            return {"pong": True, "pid": os.getpid(), "version": driver_version(), "protocol": ipc.PROTOCOL}

        def info(_: dict[str, Any]) -> dict[str, Any]:
            return {"pid": os.getpid(), "version": driver_version(), "uptime": round(time.time() - self.started, 1),
                    "mounts": self.mounts(), "modules": state.load()["modules"], "idle_after": idle_seconds(),
                    "cpu_seconds": round(time.process_time(), 3), "peak_memory_mb": peak_memory_mb()}

        def shutdown(_: dict[str, Any]) -> dict[str, Any]:
            self.request_stop("asked to stop")
            return {"stopping": True}

        def mount(params: dict[str, Any]) -> dict[str, Any]:
            catalogue.require(mount_modules(params), state.load()["modules"])
            mounted = self.manager.mount(params)
            self.beats.beat()  # the watchdog must be there before anyone is told the folder is
            return mounted

        def unmount(params: dict[str, Any]) -> dict[str, Any]:
            return self.manager.unmount(str(params["target"]), discard=bool(params.get("discard")))

        def diff(params: dict[str, Any]) -> dict[str, Any]:
            return self.manager.diff(str(params["target"]))

        def commit(params: dict[str, Any]) -> dict[str, Any]:
            return self.manager.commit(str(params["target"]), str(params["message"]), params.get("branch"), bool(params.get("push")),
                                       bool(params.get("allow_open")), params.get("into"))

        def sync(params: dict[str, Any]) -> dict[str, Any]:
            return self.manager.sync(str(params["target"]))

        def refresh(params: dict[str, Any]) -> dict[str, Any]:
            return self.manager.refresh(str(params["target"]))

        def adopt(params: dict[str, Any]) -> dict[str, Any]:
            return self.manager.adopt(str(params["target"]), str(params["into"]), str(params["message"]), params.get("branch"),
                                      bool(params.get("push")))

        def discard(params: dict[str, Any]) -> dict[str, Any]:
            return self.manager.discard(str(params["target"]))

        def receipt(params: dict[str, Any]) -> dict[str, Any]:
            return self.manager.receipt(str(params["target"]))

        def restore(params: dict[str, Any]) -> dict[str, Any]:
            return self.manager.restore_points(str(params["target"]), str(params.get("action", "list")), int(params.get("number", 0)))

        def why(params: dict[str, Any]) -> dict[str, Any]:
            return self.manager.why(str(params["target"]), str(params["file"]))

        def provenance(params: dict[str, Any]) -> dict[str, Any]:
            return self.manager.provenance(str(params["target"]), str(params["file"]))

        def hint(params: dict[str, Any]) -> dict[str, Any]:
            return self.manager.hint(str(params["target"]), params.get("pattern"), params.get("shards"))

        def show_metrics(params: dict[str, Any]) -> dict[str, Any]:
            listening = self.apply_metrics() if params.get("apply") else None
            return {"listening": listening, "text": metrics.render(self.measured())}

        def mounts(_: dict[str, Any]) -> dict[str, Any]:
            return {"mounts": self.manager.listing()}

        return {"ping": ipc.Method(ping, 5, True), "info": ipc.Method(info, 5, True), "shutdown": ipc.Method(shutdown, 5, False),
                "mount": ipc.Method(mount, 120, True), "unmount": ipc.Method(unmount, 60, True), "mounts": ipc.Method(mounts, 5, True),
                "diff": ipc.Method(diff, 30, True), "commit": ipc.Method(commit, 600, True), "discard": ipc.Method(discard, 30, True),
                "sync": ipc.Method(sync, 600, True), "refresh": ipc.Method(refresh, 120, True), "adopt": ipc.Method(adopt, 3600, True),
                "receipt": ipc.Method(receipt, 30, True), "restore": ipc.Method(restore, 120, True),
                "why": ipc.Method(why, 30, True), "provenance": ipc.Method(provenance, 30, True), "hint": ipc.Method(hint, 30, True),
                "metrics": ipc.Method(show_metrics, 30, False)}

    def run(self) -> int:
        if not state.may_start():
            return 0
        if not take_lock():
            return 0
        if threading.current_thread() is threading.main_thread():  # a shutdown or logoff: unmount and leave tidily
            signal.signal(signal.SIGTERM, lambda *_: self.request_stop("the system asked it to end"))
        ended = threading.Event()  # Windows says a logoff to a window, not with a signal
        session = winsession.watch(lambda: self.request_stop("the session is ending"), ended)
        try:
            area.sweep(pid_alive)
            # beside the start, not before it: a large cache takes a while to walk
            threading.Thread(target=area.sweep_store, args=(pid_alive,), daemon=True).start()
            secret = ipc.load_secret(create=True)
            self.server = ipc.Server(self.methods(), secret, self.touch, self.gate)
            threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True).start()
            ipc.write_endpoint(self.server.address, os.getpid(), driver_version())
            drop_old_beats()
            self.heart = threading.Thread(target=self.beats.run, args=(self.stop,), daemon=True)
            self.heart.start()
            try:
                self.apply_metrics()
            except DriverError as error:  # a busy port must not keep the Driver from starting
                print(f"metrics: {error}", file=sys.stderr)
            sharing = any([part.tick() for part in self.services.values()])
            while not self.stop.wait(TICK):
                sharing = any([part.tick() for part in self.services.values()])
                if not state.may_start():
                    self.request_stop("switched off")
                elif self.unused(time.time(), sharing):
                    self.request_stop("quiet" if self.quiet else "idle")
                self.check_quiet()
                rotate_log()
                self.manager.tick()
                self.self_repair()
            return 0
        finally:
            try:
                self.shutdown()
            finally:
                ended.set()
                if session is not None:
                    session.close()

    def shutdown(self) -> None:
        self.stop.set()
        if self.exporter is not None:
            self.exporter.shutdown()
            self.exporter.server_close()
            self.exporter = None
        if self.heart is not None:
            self.heart.join(timeout=5)
        for name, part in self.services.items():
            catalogue.MODULES[name].stop(part)
        self.manager.unmount_all()
        if self.heart is not None:  # tells a watchdog that this end is intended
            self.beats.end()
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
        clear_files()


IOPRIO_SET = {"x86_64": 251, "aarch64": 30}  # no libc function; the number is the processor's own
IOPRIO_IDLE = 3 << 13  # the class that runs only when no other program wants the disk; 0 gives the system's choice back


def _linux_priority(low: bool, threads: list[int], call: Callable[[int, int, int, int], object], number: int | None) -> None:
    """Every thread to the batch scheduler and the idle disk class, or back. Both can be undone without privileges, which
    `nice` cannot."""
    for thread in threads:
        try:
            os.sched_setscheduler(thread, os.SCHED_BATCH if low else os.SCHED_OTHER, os.sched_param(0))
        except OSError:  # the thread ended, or a sandbox forbids it: the work is paused all the same
            pass
        if number is not None:
            call(number, 1, thread, IOPRIO_IDLE if low else 0)  # 1: IOPRIO_WHO_PROCESS, which is one thread here


def peak_memory_mb() -> float:
    """The most memory this process has had resident."""
    if sys.platform == "win32":  # pragma: no cover - the combined run is on Linux; the Windows CI job runs this
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD), ("peak", ctypes.c_size_t), ("rest", ctypes.c_size_t * 7)]

        kernel32, psapi = ctypes.WinDLL("kernel32"), ctypes.WinDLL("psapi")
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        found = Counters(cb=ctypes.sizeof(Counters))
        psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(found), found.cb)
        return round(found.peak / (1 << 20), 1)
    if sys.platform == "linux":  # `ru_maxrss` keeps what the parent had: it is carried over `exec`; `VmHWM` starts anew
        with open("/proc/self/status", "rb") as status:
            return round(next(int(line.split()[1]) for line in status if line.startswith(b"VmHWM:")) / 1024, 1)
    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss  # KiB, bytes on macOS
    return round(peak / (1 << 20 if sys.platform == "darwin" else 1 << 10), 1)


def low_priority(low: bool) -> None:
    """Windows: below normal while quiet. Linux: batch scheduling and idle disk access. macOS: only the work pauses."""
    if sys.platform.startswith("linux"):  # threads that start later take over what their starter has
        import ctypes
        import platform

        _linux_priority(low, [int(name) for name in os.listdir("/proc/self/task")], ctypes.CDLL(None).syscall,
                        IOPRIO_SET.get(platform.machine()))
    if sys.platform == "win32":  # pragma: no cover - the combined run is on Linux; test_runtime covers it on Windows
        import ctypes

        kernel = ctypes.windll.kernel32
        kernel.SetPriorityClass(ctypes.c_void_p(kernel.GetCurrentProcess()), 0x4000 if low else 0x20)


def log_path() -> Path:
    return driver_home() / "logs" / "driver.log"


LOG_BYTES, LOG_FILES = 5 << 20, 5


def rotate_log() -> None:
    """Keeps `driver.log` and four older copies of 5 MB each. Copied and then cut, not renamed: the runtime and the watchdog
    hold the file open, and they write in append mode, so they carry on at its new end."""
    path = log_path()
    try:
        if path.stat().st_size <= LOG_BYTES:
            return
        for number in range(LOG_FILES - 2, 0, -1):
            older = path.with_name(f"driver.log.{number}")
            if older.exists():
                os.replace(older, path.with_name(f"driver.log.{number + 1}"))
        shutil.copyfile(path, path.with_name("driver.log.1"))
        os.truncate(path, 0)
    except OSError:  # no log yet, or a full disk: logging must never stop the Driver
        pass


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
        time.sleep(0.01)  # a mount waits for this: a coarse step rounds its time up to the next step
    raise DriverError("driver_required", f"the AV Driver runtime did not start; see {log_path()}")


def beat_path() -> Path:
    """One file per runtime: a new one must not overwrite the word with which the last one said it ended on purpose."""
    return ipc.run_dir() / f"heartbeat-{os.getpid()}"


def drop_old_beats(now: float | None = None, keep: float = 60.0) -> None:
    """Heartbeat files of runtimes that are gone, once their watchdog has long read them."""
    now = time.time() if now is None else now
    for path in ipc.run_dir().glob("heartbeat-*"):
        pid = path.name.partition("-")[2].partition(".")[0]
        try:
            if pid.isdigit() and not another_runtime(int(pid)) and now - path.stat().st_mtime > keep:
                path.unlink()
        except OSError:  # pragma: no cover - another starter removed it first
            pass


def clear_files() -> None:
    """The endpoint and lock of a runtime that is gone. A late cleanup never takes those of the runtime started since."""
    if not ipc.run_dir().is_dir():
        return
    with _one_starter(ipc.run_dir() / "runtime.starting"):  # no runtime takes the lock between the look and the removal
        endpoint = ipc.read_endpoint()
        try:
            holder = int(lock_path().read_text(encoding="ascii").strip() or "0")
        except (OSError, ValueError):
            holder = 0
        for path, owner in ((ipc.run_dir() / "endpoint.json", int((endpoint or {}).get("pid", 0))), (lock_path(), holder)):
            if another_runtime(owner):
                continue
            try:
                unlink_retrying(path)
            except OSError:
                pass


class Heartbeat:
    """Writes "<counter> <mounts>" once a second from its own thread, and only while the mount table can be locked: a
    deadlock stops it as surely as a frozen process does. Keeps one watchdog running while something is mounted.

    After the first beat the file is written through a mapping: an ordinary write waits while the system is behind with
    other writes, for longer than the watchdog waits."""

    def __init__(self, manager: Any, spawn_watchdog: Any = None) -> None:
        self.manager, self.counter = manager, 0
        self._spawn = spawn_watchdog or start_watchdog
        self._dog: Any = None
        self._starts = 0
        self._lock = threading.Lock()  # the heartbeat thread and a mount request both beat
        self._view: mmap.mmap | None = None

    def beat(self) -> None:
        with self._lock:
            self._beat()

    def _beat(self) -> None:
        mounts = self.manager.responsive()
        if mounts is None:
            return
        self.counter += 1
        if not self._write(self.counter, mounts):
            return
        if mounts == 0:
            self._dog, self._starts = None, 0
        elif self._dog is None or (self._dog.poll() is not None and self._starts < 2):  # restarted once if it dies
            self._dog = self._spawn()
            self._starts += 1

    def _write(self, counter: int, mounts: int) -> bool:
        text = f"{counter:020d} {mounts:010d}".encode("ascii")  # fixed width: rewritten in place
        if self._view is not None:
            self._view[:] = text
            return True
        partial = beat_path().with_suffix(".new")
        partial.write_bytes(text)
        try:
            os.replace(partial, beat_path())
        except OSError:  # Windows: the watchdog is reading it this very moment
            return False
        with open(beat_path(), "r+b") as handle:
            self._view = mmap.mmap(handle.fileno(), len(text))
        return True

    def end(self) -> None:
        """The last word, so that a watchdog knows this end is intended."""
        with self._lock:
            self._write(0, 0)
            if self._view is not None:
                self._view.close()
                self._view = None

    def run(self, stop: threading.Event, every: float = 1.0) -> None:
        seen = self.counter
        try:
            while not stop.wait(every):
                try:
                    self.beat()
                except OSError as error:  # pragma: no cover - a full disk; the watchdog then sees a still heartbeat
                    print(f"heartbeat: {error}", file=sys.stderr)
                if self.counter != seen:
                    seen = self.counter
                    report_a_stall(self._dog is not None)
        finally:
            report_a_stall(False)


def report_a_stall(watched: bool, after: float = STALL_REPORT) -> None:
    """While something is mounted: unless called again within `after` seconds, every thread's stack goes to the log,
    before the watchdog ends the process. It is written by a thread that needs no Python lock."""
    try:
        if watched:
            faulthandler.dump_traceback_later(after, file=sys.stderr)
        else:
            faulthandler.cancel_dump_traceback_later()
    except (AttributeError, OSError, ValueError):  # a stderr with no file behind it
        pass


def start_watchdog() -> subprocess.Popen[bytes]:
    script = Path(__file__).with_name("watchdog.py")
    log_path().parent.mkdir(parents=True, exist_ok=True)
    with open(log_path(), "ab") as log:
        return subprocess.Popen([sys.executable, "-I", "-S", str(script), str(os.getpid()), str(beat_path()), sys.executable],
                                stdin=subprocess.DEVNULL, stdout=log, stderr=log, close_fds=True, **detached())


def detached() -> dict[str, Any]:
    if sys.platform == "win32":  # pragma: no cover - the combined run is on Linux; the Driver tests cover it on Windows
        # CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW. Not DETACHED_PROCESS: it cancels NO_WINDOW, and the python that a
        # virtual environment's launcher starts would then open a visible console window of its own.
        return {"creationflags": 0x00000200 | 0x08000000}
    return {"start_new_session": True}


def spawn() -> None:
    log_path().parent.mkdir(parents=True, exist_ok=True)
    rotate_log()
    log = open(log_path(), "ab")
    flags = detached()
    process = subprocess.Popen([sys.executable, "-m", "av_driver.core.runtime"], stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                               close_fds=True, **flags)
    # a long-lived starter must reap it: an unreaped, dead runtime still looks alive to every process id check
    threading.Thread(target=process.wait, daemon=True, name="av-driver-reap").start()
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
    level = logging.getLevelName(os.environ.get("AV_DRIVER_LOG", "").upper() or "WARNING")
    logging.basicConfig(level=level if isinstance(level, int) else logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return Runtime().run()


if __name__ == "__main__":
    raise SystemExit(main())
