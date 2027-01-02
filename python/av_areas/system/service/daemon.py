"""Starting, stopping and asking after the background daemon of a repository. The daemon's own process is the command
line running commands, so it stays in `av_cli.daemon`; here it is only named."""
from __future__ import annotations

import os
import subprocess
import sys
import time

from av_engine import daemon_client, daemon_common
from av_engine.callsite import repository
from av_engine.daemon_protocol import PROTOCOL_VERSION
from av_engine.fsutil import module_command

from .. import contracts

READY_WAIT_SECONDS = 3.0


def start(request: contracts.StartDaemon, context) -> dict:
    """`already_running`, or whether a new daemon reported ready within a few seconds."""
    repo_root = repository(context)
    existing = daemon_client.read_status(repo_root, request.cli_version)
    if existing:
        return {"already_running": True, "status": existing}
    lock_path = daemon_common.lock_file(repo_root, PROTOCOL_VERSION, request.cli_version)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
    except FileExistsError:
        # Another start may have just won the race, or a crashed daemon left its lock: look whether one is alive.
        existing = daemon_client.read_status(repo_root, request.cli_version)
        if existing:
            return {"already_running": True, "status": existing}
        lock_path.unlink(missing_ok=True)  # stale -- clear it and fall through to spawn

    args = [*module_command("av_cli.daemon"), str(repo_root), request.cli_version]
    if request.idle_timeout is not None:
        args.append(str(request.idle_timeout))
    daemon_client.spawn_detached(args)  # the daemon removes the lock once it is listening

    # Best-effort: a caller that needs the daemon ready this instant asks `status`.
    deadline = time.monotonic() + READY_WAIT_SECONDS
    status = None
    while time.monotonic() < deadline:
        status = daemon_client.read_status(repo_root, request.cli_version)
        if status:
            break
        time.sleep(0.1)
    return {"already_running": False, "status": status}


def stop(request: contracts.DaemonVersion, context) -> dict:
    repo_root = repository(context)
    status = daemon_client.read_status(repo_root, request.cli_version)
    if not status:
        return {"was_running": False}
    pid = status.get("pid")
    stopped = False
    if pid:
        try:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, check=False)
            else:
                os.kill(pid, 15)  # SIGTERM
            stopped = True
        except OSError:
            pass
    state_path = daemon_common.state_file(repo_root, PROTOCOL_VERSION, request.cli_version)
    for path in (state_path, state_path.with_suffix(".key")):
        path.unlink(missing_ok=True)
    return {"was_running": True, "stopped": stopped}


def status(request: contracts.DaemonVersion, context) -> dict:
    found = daemon_client.read_status(repository(context), request.cli_version)
    return {"running": found is not None, **(found or {})}
