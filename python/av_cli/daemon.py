"""V1.5.0: the `av daemon` server -- a warm interpreter that executes allowlisted commands
(`daemon_common.ALLOWED_COMMANDS`) on behalf of a thin client (`launcher.py`), skipping the
~450-600ms `import av_cli.main` cost on every invocation. Auto-spawned by default; see `daemon_common.enabled_mode`.

Design invariants (see the V1.5.0 plan's trap table for the reasoning behind each):
  - No write-back cache, ever. Every command runs against the real filesystem exactly as
    the in-process path would; the daemon's only "cache" is a warm interpreter and a warm
    `aether_core` module. State is revalidated by stat on every request (see
    `_state_is_fresh`), never trusted from a previous request.
  - Exactly one command executes at a time (a real lock, not just best-effort) -- this
    preserves the single-writer invariant around `_finalize_commit` for free.
  - The daemon calls the SAME click command objects the in-process path uses
    (`cli.main(argv, standalone_mode=False, ...)`), not a parallel implementation --
    this is what makes byte-identical-output testing against the in-process path possible.
  - Any failure here must be recoverable by the client falling back in-process; the daemon
    must never be the reason a command fails that would otherwise have succeeded.
"""
from __future__ import annotations

import contextlib
import hmac
import io
import json
import os
import re
import secrets
import socket
import sys
import threading
import time
from pathlib import Path

from av_engine import statcache
from av_engine import daemon_common
from .daemon_protocol import (
    PROTOCOL_VERSION,
    ProtocolError,
    build_error_response,
    build_ok_response,
    decode_frame,
    encode_frame,
)

#: Recent commit intents are kept so a retry after a lost response replays the recorded result instead of committing again.
INTENT_FILE = "daemon-intents.json"
INTENT_KEEP = 64
INTENT_TTL_SECONDS = 900.0

IDLE_TIMEOUT_SECONDS = 900
MAX_CONSECUTIVE_INTERNAL_ERRORS = 3
# V1.6.0 (WS6.1): seconds of inactivity before the idle-trim watchdog releases what it can
# back to the OS -- separate from IDLE_TIMEOUT_SECONDS (which exits the process entirely).
# A long-lived auto-spawned daemon's memory only ever grew before this; a modest default
# means most real idle gaps between commands (a human reading output, a training epoch)
# actually trigger it, not just the eventual full shutdown.
DEFAULT_TRIM_AFTER_SECONDS = 30.0
# The real allowlist filtering happens client-side now (daemon_client.call_daemon, before a
# single byte goes on the wire) -- see daemon_common.allowlisted_env's docstring for why.
# Re-exported here, and re-applied in _execute() below, purely as defense in depth: never
# trust a request's `env` field to already be filtered just because today's only client
# filters it.
allowlisted_env = daemon_common.allowlisted_env


class _PoisonedDaemon(Exception):
    """Raised internally to trigger a clean shutdown after too many consecutive internal
    errors -- never let a daemon serve garbage indefinitely once something is clearly wrong
    with it."""


#: where the code of served commands lives, below the folder that holds the packages
_WATCHED = ("av_cli/*.py", "av_core/*.py", "av_engine/*.py", "av_areas/*.py", "av_areas/*/*.py",
            "av_areas/*/command/*.py", "av_areas/*/service/*.py")


class DaemonServer:
    def __init__(self, repo_root: Path, cli_version: str, idle_timeout: float = IDLE_TIMEOUT_SECONDS):
        self.repo_root = Path(repo_root).resolve()
        self.cli_version = cli_version
        self.idle_timeout = idle_timeout
        self._quiet_looked = time.monotonic()
        self.token = secrets.token_hex(32)
        self._exec_lock = threading.Lock()
        self._last_activity = time.monotonic()
        self._consecutive_errors = 0
        self._self_check_snapshot: tuple | None = None
        self._stop = threading.Event()
        self.requests_served = 0
        self.started_at = time.time()
        # V1.6.0 (WS6.1): idle-trim state. `_trim_after_secs` reads the env once at daemon
        # startup (not per-check) -- a daemon's env doesn't change over its own lifetime.
        try:
            self._trim_after_secs = float(os.environ.get("AV_DAEMON_TRIM_SECS", "") or DEFAULT_TRIM_AFTER_SECONDS)
        except ValueError:
            self._trim_after_secs = DEFAULT_TRIM_AFTER_SECONDS
        self._trimmed_at: float | None = None
        self._intents: dict[str, dict] | None = None
        self.trim_count = 0
        self._state_refreshed_at = 0.0
        self._drift_checked_at = 0.0
        self._drifted = False

    # -- self-check / staleness -------------------------------------------------

    def _current_self_check(self) -> tuple:
        """(mtime_ns, size) of every watched file: a difference means this daemon's code is stale."""
        stamps = []
        for p in self._watched_files():
            try:
                st = p.stat()
                stamps.append((str(p), st.st_mtime_ns, st.st_size))
            except OSError:
                stamps.append((str(p), None, None))
        return tuple(stamps)

    def _watched_files(self) -> list[Path]:
        # Every module a served command can run: on an editable install, an edit to one of them would
        # otherwise be served stale until the daemon's idle timeout.
        packages = Path(__file__).resolve().parent.parent
        files = [path for pattern in _WATCHED for path in sorted(packages.glob(pattern))]
        try:
            import aether_core

            if getattr(aether_core, "__file__", None):
                files.append(Path(aether_core.__file__).resolve())
        except ImportError:
            pass
        return files

    def _version_drifted(self, min_interval: float = 2.0) -> bool:
        """Stat-compares a few hundred files, so it runs at most once per `min_interval` and a drift
        verdict sticks (the daemon is stale for good once its code changed)."""
        if self._drifted:
            return True
        now = time.monotonic()
        if self._self_check_snapshot is not None and now - self._drift_checked_at < min_interval:
            return False
        self._drift_checked_at = now
        current = self._current_self_check()
        if self._self_check_snapshot is None:
            self._self_check_snapshot = current
            return False
        self._drifted = current != self._self_check_snapshot
        return self._drifted

    # -- request handling ---------------------------------------------------

    def handle_request(self, request: dict) -> dict:
        if not isinstance(request, dict) or request.get("protocol") != PROTOCOL_VERSION:
            return build_error_response("version_skew")
        if not hmac.compare_digest(str(request.get("token", "")), self.token):
            return build_error_response("auth_failed")
        if request.get("cli_version") != self.cli_version or self._version_drifted():
            return build_error_response("version_skew")

        argv = request.get("argv") or []
        if not argv or daemon_common.first_subcommand(argv) not in daemon_common.ALLOWED_COMMANDS:
            return build_error_response("not_allowed")

        acquired = self._exec_lock.acquire(timeout=0.25)
        if not acquired:
            return build_error_response("busy")
        try:
            self._last_activity = time.monotonic()
            self.requests_served += 1
            try:
                intent = self._commit_intent(request, argv)
                recorded = self._recorded_intent(intent) if intent else None
                result = self._replay(request, recorded) if recorded else self._execute(request)
                if intent and not recorded:
                    self._record_intent(intent, result)
                self._consecutive_errors = 0
                return result
            except Exception as exc:  # pragma: no cover - defensive last resort
                self._consecutive_errors += 1
                if self._consecutive_errors >= MAX_CONSECUTIVE_INTERNAL_ERRORS:
                    self._stop.set()
                return build_error_response(f"internal: {exc}")
        finally:
            self._exec_lock.release()

    # -- commit idempotency ------------------------------------------------------

    @staticmethod
    def _commit_intent(request: dict, argv: list[str]) -> str | None:
        intent = request.get("intent_id")
        if isinstance(intent, str) and re.fullmatch(r"[0-9a-f]{32}", intent) and daemon_common.first_subcommand(argv) == "commit":
            return intent
        return None

    def _load_intents(self) -> dict[str, dict]:
        if self._intents is None:
            try:
                loaded = json.loads((self.repo_root / ".av" / INTENT_FILE).read_text(encoding="utf-8"))
                self._intents = loaded if isinstance(loaded, dict) else {}
            except (OSError, ValueError):
                self._intents = {}
        return self._intents

    def _recorded_intent(self, intent: str) -> dict | None:
        entry = self._load_intents().get(intent)
        if isinstance(entry, dict) and time.time() - float(entry.get("at", 0)) < INTENT_TTL_SECONDS:
            return entry
        return None

    def _record_intent(self, intent: str, result: dict) -> None:
        """Remembers the outcome of an executed commit (kept in memory and in `.av/`, so a restarted daemon still knows)."""
        if result.get("error"):
            return
        now = time.time()
        intents = {k: v for k, v in self._load_intents().items() if now - float(v.get("at", 0)) < INTENT_TTL_SECONDS}
        intents[intent] = {"at": now, "stdout": result.get("stdout", ""), "stderr": result.get("stderr", ""),
                           "exit_code": result.get("exit_code", 1)}
        self._intents = dict(sorted(intents.items(), key=lambda kv: kv[1]["at"])[-INTENT_KEEP:])
        with contextlib.suppress(OSError):
            from av_engine.fsutil import atomic_write_text

            # No fsync: it guards against this process dying, which keeps the OS cache; a power cut takes the retrying client too.
            atomic_write_text(self.repo_root / ".av" / INTENT_FILE, json.dumps(self._intents), durable=False)

    def _replay(self, request: dict, recorded: dict) -> dict:
        nonce = str(request.get("nonce", ""))
        mac = hmac.new(self.token.encode("utf-8"), nonce.encode("utf-8"), "sha256").hexdigest()
        return build_ok_response(server_nonce_mac=mac, stdout=recorded.get("stdout", ""), stderr=recorded.get("stderr", ""),
                                 exit_code=int(recorded.get("exit_code", 1)))

    def _execute(self, request: dict) -> dict:
        from .main import cli  # heavy import -- fine here, the daemon pays it once at startup
        from av_engine import editions

        editions.main_installed.cache_clear()  # AV Main may have been installed while this process lived

        argv = request["argv"]
        cwd = request.get("cwd") or str(self.repo_root)
        env_overlay = allowlisted_env(request.get("env") or {})
        # Tells commands they run inside a long-lived process (e.g. `add` releases the C++
        # pool right after its batch instead of leaving idle threads until the trim).
        # Restored with the rest of the overlay below, so it never leaks past the request.
        env_overlay["AV_DAEMON_SERVING"] = "1"

        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        cached = statcache.command_key(argv)
        old_cwd = os.getcwd()
        old_env = {k: os.environ.get(k) for k in env_overlay}
        exit_code = 0
        try:
            os.chdir(cwd)
            os.environ.update(env_overlay)
            watch = statcache.recording(self.repo_root) if cached else contextlib.nullcontext()
            with watch as seen, contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
                try:
                    cli.main(args=argv, prog_name="av", standalone_mode=False)
                except SystemExit as exc:
                    exit_code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
                except Exception as exc:  # click's own ClickException etc.
                    import click

                    if isinstance(exc, click.ClickException):
                        exc.show(file=stderr_buf)
                        exit_code = exc.exit_code
                    else:
                        raise
            if seen and exit_code == 0:
                statcache.save(self.repo_root, cached, seen, request, stdout_buf.getvalue(), stderr_buf.getvalue(),
                               self.cli_version)
        finally:
            os.chdir(old_cwd)
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

        nonce = str(request.get("nonce", ""))
        mac = hmac.new(self.token.encode("utf-8"), nonce.encode("utf-8"), "sha256").hexdigest()
        return build_ok_response(
            server_nonce_mac=mac, stdout=stdout_buf.getvalue(), stderr=stderr_buf.getvalue(),
            exit_code=exit_code,
        )

    # -- lifecycle ------------------------------------------------------------

    def idle_seconds(self) -> float:
        return time.monotonic() - self._last_activity

    def should_stop(self) -> bool:
        if self._stop.is_set():
            return True
        if not self.repo_root.exists() or not (self.repo_root / ".av").exists():
            return True
        if self.idle_seconds() > self.idle_timeout:
            return True
        return self._quiet_wanted()

    def _quiet_wanted(self) -> bool:
        """Quiet mode ends an idle helper; looked up every ten seconds at most."""
        now = time.monotonic()
        if self._exec_lock.locked() or now - self._quiet_looked < 10:  # never in the middle of a command
            return False
        self._quiet_looked = now
        from av_engine import quiet

        return quiet.active()

    def write_state_file(self, endpoint: str) -> None:
        self._endpoint = endpoint
        state = {
            "pid": os.getpid(), "started_at": self.started_at, "protocol": PROTOCOL_VERSION,
            "cli_version": self.cli_version, "repo_root": str(self.repo_root), "endpoint": endpoint,
            **self._live_status_fields(),
        }
        path = daemon_common.state_file(self.repo_root, PROTOCOL_VERSION, self.cli_version)
        path.parent.mkdir(parents=True, exist_ok=True)

        # Token written BEFORE the state file, deliberately: a client only ever discovers
        # this daemon by first seeing the state file exist (see daemon_client._read_state /
        # _wait_for_state_file in tests), so by the time that's observable the token file
        # must already be the real, final one -- otherwise a client could read a not-yet-
        # written or about-to-be-replaced token and either fail spuriously or (worse) race
        # a stale one.
        token_path = path.with_suffix(".key")
        # The token never changes for the life of the process, so the periodic
        # refresh_state_file() only pays this write once -- but a missing/foreign key
        # file is always corrected, keeping the ordering guarantee above intact.
        current = None
        with contextlib.suppress(OSError):
            current = token_path.read_text(encoding="utf-8")
        if current != self.token:
            tmp_key = token_path.with_suffix(".key.tmp")
            tmp_key.write_text(self.token, encoding="utf-8")
            os.replace(tmp_key, token_path)
            with contextlib.suppress(OSError):
                os.chmod(token_path, 0o600)

        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state), encoding="utf-8")
        os.replace(tmp, path)
        # The launcher's first fallback spawned this daemon: publish the discovery file now so its next call goes direct.
        daemon_common.write_launcher_discovery(self.repo_root, PROTOCOL_VERSION, self.cli_version, endpoint, os.getpid())

    def refresh_state_file_throttled(self, min_interval: float = 5.0) -> None:
        """Called after the response is sent: the state write (RSS probes, JSON, rename) must
        not sit on the request's critical path, and `daemon status` needs no fresher data."""
        now = time.monotonic()
        if now - self._state_refreshed_at < min_interval:
            return
        self._state_refreshed_at = now
        self.refresh_state_file()

    def refresh_state_file(self) -> None:
        """Re-writes the state file with current `_live_status_fields()` -- called after
        each served request and after each idle trim, so `av daemon status` (which just
        reads this file, never talks to the running daemon) reflects something more recent
        than "whatever was true at startup". Best-effort: a daemon mid-shutdown racing its
        own `cleanup_state_files()` just means this recreates a file about to be removed
        anyway, not a correctness issue."""
        with contextlib.suppress(OSError, AttributeError):
            self.write_state_file(self._endpoint)

    def _live_status_fields(self) -> dict:
        fields: dict = {
            "uptime_s": round(time.time() - self.started_at, 3),
            "requests_served": self.requests_served,
            "trimmed": self.trim_count > 0,
        }
        rss_mb = _process_rss_mb()
        if rss_mb is not None:
            fields["rss_mb"] = rss_mb
        peak_mb = _process_peak_rss_mb()
        if peak_mb is not None:
            fields["peak_rss_mb"] = peak_mb
        return fields

    # -- idle trim --------------------------------------------------------------

    def maybe_trim_idle(self) -> bool:
        """Best-effort memory trim once per idle period, armed again only by the next
        served request. Never contends with a real command: a non-blocking lock acquire
        means a request that arrives mid-trim just finds nothing to skip (the trim either
        already finished or backed off), and a trim that can't get the lock simply retries
        on the watchdog's next tick."""
        if self.idle_seconds() < self._trim_after_secs:
            return False
        if self._trimmed_at is not None and self._trimmed_at >= self._last_activity:
            return False  # already trimmed during this idle stretch
        if not self._exec_lock.acquire(timeout=0):
            return False
        try:
            with contextlib.suppress(ImportError):
                import aether_core

                aether_core.release_pool()
            import gc

            # The stat-validated config cache is re-populated on the next request; while
            # idle it is just a deep copy of every config this daemon ever loaded.
            with contextlib.suppress(ImportError, AttributeError):
                from . import core

                core._config_cache.clear()
            with contextlib.suppress(ImportError):
                from av_engine.client import drop_shared_clients

                drop_shared_clients()
            gc.collect()
            _malloc_trim()
            self._trimmed_at = time.monotonic()
            self.trim_count += 1
        finally:
            self._exec_lock.release()
        self.refresh_state_file()
        return True

    def cleanup_state_files(self) -> None:
        """Removes this daemon's state files, but never another live daemon's: a second daemon
        that lost the endpoint race must not delete the winner's files."""
        from av_engine import fswatch

        fswatch.reset()
        path = daemon_common.state_file(self.repo_root, PROTOCOL_VERSION, self.cli_version)
        with contextlib.suppress(OSError, ValueError):
            if json.loads(path.read_text(encoding="utf-8")).get("pid") != os.getpid():
                return
        for p in (path, path.with_suffix(".key")):
            with contextlib.suppress(OSError):
                p.unlink()

    def warm_up(self) -> None:
        """Imports everything an allowlisted command needs before the daemon advertises
        itself, so the first served request costs the same as the hundredth. Best-effort: a
        failed import only means that request pays for it."""
        with contextlib.suppress(Exception):
            import click

            from av_engine import client  # noqa: F401 -- `requests` and the sync path
            from av_engine import sync  # noqa: F401 -- `requests` and the sync path
            from . import core  # noqa: F401 -- `requests` and the sync path
            from .main import cli

            ctx = click.Context(cli)
            for name in sorted(daemon_common.ALLOWED_COMMANDS):
                cli.get_command(ctx, name)
            with contextlib.suppress(ImportError):
                import aether_core  # noqa: F401

    def release_spawn_lock(self) -> None:
        """The spawn lock (see daemon_client.maybe_auto_spawn) stays until this daemon is
        listening, so concurrent clients don't each start one."""
        with contextlib.suppress(OSError):
            daemon_common.lock_file(self.repo_root, PROTOCOL_VERSION, self.cli_version).unlink()


def _malloc_trim() -> None:
    """Hands freed heap pages back to the OS on glibc Linux -- the piece `gc.collect()`
    alone can't do, since CPython's own allocator (and glibc's under it) is free to keep
    memory it once used mapped for reuse. A no-op everywhere else (musl, macOS, Windows):
    best-effort, never a reason to fail the trim."""
    if not sys.platform.startswith("linux"):
        return
    with contextlib.suppress(OSError, AttributeError):
        import ctypes

        ctypes.CDLL("libc.so.6").malloc_trim(0)


def _process_rss_mb() -> float | None:
    """This process' resident set size in MiB -- `av daemon status`'s `rss_mb` field, the
    number the idle trim exists to shrink. Probes live in `sysres` (shared with doctor,
    staging, benchmarks); this wrapper keeps the daemon's own import surface minimal."""
    from av_engine.sysres import current_rss_mb

    return current_rss_mb()


def _process_peak_rss_mb() -> float | None:
    from av_engine.sysres import peak_rss_mb

    return peak_rss_mb()


# ---------------------------------------------------------------------------
# Transport: one connection handled fully before the next is accepted (matches the
# single-exec-lock model above -- there is never a reason to accept a second connection
# while the first is mid-request, since it would just block on the lock anyway).
# ---------------------------------------------------------------------------


def _start_should_stop_watchdog(server: DaemonServer, check_interval: float = 2.0) -> None:
    """Windows' `_winapi.ConnectNamedPipe` (used by `run_windows` below) blocks
    indefinitely waiting for a client -- with no client ever connecting, `should_stop()`
    (idle timeout, `.av` removed, poisoned-daemon shutdown) would never get re-checked and
    the process would never exit on its own. POSIX's `listener.settimeout(1.0)` accept loop
    already polls `should_stop()` on its own, but this watchdog is started unconditionally
    on both platforms for one uniform, simple guarantee: `should_stop()` becoming true is
    *always* honored within `check_interval`, never dependent on a connection arriving.
    `os._exit()` (not `sys.exit()`) because the main thread may be blocked in a C-level
    blocking call it cannot be interrupted out of -- cleanup runs here, in the watchdog,
    since the main thread's own `finally` block will never get a chance to.

    V1.6.0 (WS6.1): the same 2s tick also drives `maybe_trim_idle()` -- one thread, one
    cadence, for both "should this process exit" and "should this process shrink" checks.
    """
    def _watch():
        while not server.should_stop():
            time.sleep(check_interval)
            server.maybe_trim_idle()
        server.cleanup_state_files()
        os._exit(0)

    threading.Thread(target=_watch, daemon=True).start()


def _serve_connection(server: DaemonServer, recv, send, close) -> None:
    try:
        request = decode_frame(recv)
    except (ProtocolError, OSError):
        # V1.6.0 real bug (found by the native launcher's own test suite, driving a REAL
        # `read_status()` zero-op "is this reachable" connect against a REAL live daemon --
        # every existing test mocked `read_status` and so never actually exercised this):
        # a client that connects and disconnects without ever sending anything (exactly
        # what `read_status()` -- used by both `av daemon status` and `maybe_auto_spawn` --
        # deliberately does) makes the blocking read inside `decode_frame` raise
        # `BrokenPipeError`/`ConnectionResetError` (both `OSError`), not `ProtocolError`.
        # That was uncaught here, so it propagated out of `_serve_connection`, out of the
        # `run_windows`/`run_posix` accept loop, and killed the ENTIRE daemon thread --
        # meaning a single `av daemon status` (or ANY auto-spawn check) against a running
        # daemon could take it down for every other client. Same treatment as a malformed
        # frame: just close this one connection and keep serving.
        close()
        return
    try:
        response = server.handle_request(request)
    except Exception as exc:  # pragma: no cover - defensive
        response = build_error_response(f"internal: {exc}")
    try:
        send(encode_frame(response))
    except OSError:
        pass
    close()
    server.refresh_state_file_throttled()


def run_posix(server: DaemonServer) -> None:
    sock_path = daemon_common.posix_socket_path(server.repo_root, PROTOCOL_VERSION, server.cli_version)
    sock_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        probe.settimeout(0.5)
        probe.connect(str(sock_path))
        return  # another daemon is already serving this endpoint; leave its files alone
    except OSError:
        pass
    finally:
        probe.close()
    with contextlib.suppress(FileNotFoundError):
        sock_path.unlink()

    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        listener.bind(str(sock_path))
        os.chmod(sock_path, 0o600)
        listener.listen(4)
        listener.settimeout(1.0)
        server.warm_up()
        server.write_state_file(str(sock_path))
        server.release_spawn_lock()
        try:
            while not server.should_stop():
                try:
                    conn, _ = listener.accept()
                except socket.timeout:
                    continue
                with conn:
                    conn.settimeout(30.0)
                    _serve_connection(
                        server, lambda n: conn.recv(n), lambda b: conn.sendall(b), lambda: None  # noqa: B023 -- served synchronously
                    )
        finally:
            server.cleanup_state_files()
    finally:
        listener.close()
        with contextlib.suppress(FileNotFoundError):
            sock_path.unlink()


def _create_pipe(_winapi, pipe_name: str, first: bool):
    flags = _winapi.PIPE_ACCESS_DUPLEX
    if first:
        flags |= getattr(_winapi, "FILE_FLAG_FIRST_PIPE_INSTANCE", 0)
    # Byte mode is the absence of the MESSAGE flags (both constants are 0 in Win32); CPython's
    # _winapi only names the message-mode ones.
    return _winapi.CreateNamedPipe(
        pipe_name, flags, 0 | _winapi.PIPE_WAIT,
        _winapi.PIPE_UNLIMITED_INSTANCES, 65536, 65536, 0, _winapi.NULL,
    )


def run_windows(server: DaemonServer) -> None:
    import _winapi  # stdlib on Windows; import cost only paid server-side

    pipe_name = daemon_common.windows_pipe_name(server.repo_root, PROTOCOL_VERSION, server.cli_version)
    try:
        handle = _create_pipe(_winapi, pipe_name, first=True)
    except OSError:
        return  # FIRST_PIPE_INSTANCE refused: another daemon already serves this endpoint
    server.warm_up()
    server.write_state_file(pipe_name)
    server.release_spawn_lock()
    try:
        while not server.should_stop():
            try:
                _winapi.ConnectNamedPipe(handle, _winapi.NULL)
            except OSError:
                pass  # a client may have connected between CreateNamedPipe and here -- fine
            # The next instance exists before this client is served, so a client arriving
            # during the request never finds the pipe missing.
            current, handle = handle, _create_pipe(_winapi, pipe_name, first=False)

            def _recv(n, _h=current):
                data, _ = _winapi.ReadFile(_h, n)
                return data

            def _send(b, _h=current):
                _winapi.WriteFile(_h, b)

            try:
                _serve_connection(server, _recv, _send, lambda: None)
            finally:
                with contextlib.suppress(OSError):
                    _winapi.CloseHandle(current)
    finally:
        server.cleanup_state_files()


def run(repo_root: Path, cli_version: str, idle_timeout: float = IDLE_TIMEOUT_SECONDS) -> None:
    server = DaemonServer(repo_root, cli_version, idle_timeout)
    _start_should_stop_watchdog(server)
    if sys.platform == "win32":
        run_windows(server)
    else:
        run_posix(server)


if __name__ == "__main__":  # pragma: no cover - exercised via subprocess, not unit tests
    # Spawned by `av daemon start` as `python -m av_cli.daemon <repo_root> <cli_version>
    # [idle_timeout]` -- a real, unpatched interpreter invocation, not a normal test path.
    _repo_root = Path(sys.argv[1])
    _cli_version = sys.argv[2]
    _idle_timeout = float(sys.argv[3]) if len(sys.argv) > 3 else IDLE_TIMEOUT_SECONDS
    run(_repo_root, _cli_version, _idle_timeout)
