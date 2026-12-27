"""Models that are on a card inside a running program, seen from outside: `av driver model list|switch|release`. A session
opts in by name; the program then answers requests of the same user over a local channel while it keeps running."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
import time
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client, Listener
from pathlib import Path
from typing import Any

from av_driver.accel.sharing import secret, socket_path
from av_driver.core.files import atomic_write_json, driver_home
from av_driver.core.runtime import pid_alive
from av_driver.errors import DriverError

NAME_LIMIT = 64
REQUEST_WAIT = 10.0  # for a caller to send what it wants, so a silent one does not hold the channel
ANSWER_WAIT = 660.0  # for the program to answer: a switch loads tensors first


def _folder() -> Path:
    folder = driver_home() / "models"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    return folder


def _record(name: str) -> Path:
    if not name or len(name) > NAME_LIMIT or not all(c.isalnum() or c in "-_." for c in name) or name.startswith("."):
        raise DriverError("validation", f"'{name}' is not a session name: letters, digits, '-', '_' and '.'")
    return _folder() / f"{name}.json"


def _address(name: str) -> str:
    key = hashlib.sha256(f"{driver_home()}|{name}|{os.getpid()}".encode()).hexdigest()[:24]
    if sys.platform == "win32":
        return rf"\\.\pipe\av-driver-model-{key}"
    return socket_path("models", key)


SAVE_KEPT = 86_400  # seconds a save of an ended program stays listed when it did not reach a commit


def record_save(name: str, message: str, phase: str, commit: str = "", error: str = "") -> None:
    """Notes where a save from the card stands, so that `av driver status` can say it. Never fails the save."""
    folder = driver_home() / "saves"
    key = hashlib.sha256(f"{name}|{message}".encode()).hexdigest()[:12]
    try:
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        atomic_write_json(folder / f"{os.getpid()}-{key}.json", {"version": 1, "name": name, "pid": os.getpid(), "message": message,
                                                                  "phase": phase, "commit": commit, "error": error})
    except OSError:
        pass


def saves(now: float | None = None) -> list[dict[str, Any]]:
    """Saves of running programs, and for a day those of ended programs that did not reach a commit."""
    found = []
    for path in sorted((driver_home() / "saves").glob("*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            alive = pid_alive(int(record["pid"]))
            if not alive and record["phase"] != "committed":
                record["phase"] = "interrupted" if record["phase"] != "failed" else "failed"
                alive = (time.time() if now is None else now) - path.stat().st_mtime < SAVE_KEPT
        except (OSError, ValueError, KeyError, TypeError):
            alive = False
        if alive:
            found.append(record)
        else:
            path.unlink(missing_ok=True)
    return found


def sessions() -> list[dict[str, Any]]:
    """The running sessions; records of programs that ended are removed."""
    found = []
    for path in sorted(_folder().glob("*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            alive = pid_alive(int(record["pid"]))
        except (OSError, ValueError, KeyError, TypeError):
            alive = False
        if alive:
            found.append(record)
        else:
            path.unlink(missing_ok=True)
    return found


class Controller:
    """Answers for one `ModelSession` until `close()`."""

    def __init__(self, session: Any, name: str, about: dict[str, Any]) -> None:
        record = _record(name)
        if any(r["name"] == name for r in sessions()):
            raise DriverError("name_conflict", f"a session named '{name}' is running already")
        self.session, self.name, self.about, self.path = session, name, about, record
        self.address, self.key = _address(name), secret()
        if sys.platform != "win32":
            Path(self.address).unlink(missing_ok=True)
        self.listener = Listener(self.address, authkey=self.key)
        self.closed = threading.Event()
        self._write()
        self.thread = threading.Thread(target=self._serve, daemon=True, name=f"av-driver-model-{name}")
        self.thread.start()

    def _write(self) -> None:
        atomic_write_json(self.path, {"version": 1, "name": self.name, "pid": os.getpid(), "address": self.address,
                                      "ref": self.session.ref, "device": self.session.device, **self.about})

    def _serve(self) -> None:
        while not self.closed.is_set():
            try:
                connection = self.listener.accept()
            except Exception:  # a wrong secret or a caller that went away must not end the listening
                continue
            with connection:
                if self.closed.is_set():
                    return
                try:
                    if connection.poll(REQUEST_WAIT):
                        connection.send(self._answer(connection.recv()))
                except (EOFError, OSError):
                    pass

    def _answer(self, request: Any) -> dict[str, Any]:
        try:
            if request["do"] == "switch":
                report = self.session.switch(str(request["ref"]))
                self._write()
                return {"ok": report}
            if request["do"] == "release":
                self.session.release()
                self._write()
                return {"ok": {"released": self.name}}
            return {"error": ("validation", "unknown request")}
        except DriverError as error:
            return {"error": (error.reason, str(error))}
        except Exception as error:  # reported to the caller, the program goes on
            return {"error": ("validation", f"{type(error).__name__}: {error}")}

    def close(self) -> None:
        if self.closed.is_set():
            return
        self.closed.set()
        # Not waited for: when the listener is busy it sees `closed` and never accepts, and the handshake of this call would
        # not return. Closing the listener ends it.
        threading.Thread(target=self._wake, daemon=True).start()
        self.thread.join(timeout=10)
        self.listener.close()
        self.path.unlink(missing_ok=True)

    def _wake(self) -> None:
        try:
            Client(self.address, authkey=self.key).close()
        except (OSError, EOFError, AuthenticationError):
            pass


def ask(name: str, request: dict[str, Any]) -> dict[str, Any]:
    record = next((r for r in sessions() if r["name"] == name), None)
    if record is None:
        _record(name)  # says when the name itself is wrong
        raise DriverError("not_found", f"no running session is named '{name}'; see: av driver model list")
    try:
        with Client(record["address"], authkey=secret()) as connection:
            connection.send(request)
            if not connection.poll(ANSWER_WAIT):
                raise OSError(f"no answer within {ANSWER_WAIT:.0f} s")
            answer = connection.recv()
    except (OSError, EOFError) as exc:
        raise DriverError("validation", f"the program holding '{name}' does not answer: {exc}") from exc
    if "error" in answer:
        raise DriverError(*answer["error"])
    return dict(answer["ok"])
