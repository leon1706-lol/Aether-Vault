"""One copy of a model in graphics memory for several programs of the same user (`DriverShare`). A small owner process per
model loads it once and hands out CUDA or HIP memory handles; it counts its users through their connections, so a program that
dies no longer counts, and it ends with the last one. A shared copy cannot be write-protected on the card: it is handed out as
read-only, and `verify()` checks it against the digests of what was loaded.

Run by `open_shared`: `python -m av_driver.accel.sharing SPEC.json`."""
from __future__ import annotations

import hashlib
import itertools
import json
import os
import secrets
import stat
import subprocess
import sys
import tempfile
import threading
import time
from multiprocessing.connection import Client, Connection, Listener
from pathlib import Path
from typing import Any

from av_driver.accel import dlpack, loader
from av_driver.accel.backend import Session
from av_driver.core.files import atomic_write_json, driver_home
from av_driver.errors import DriverError
from av_driver.rules import share

ALIGN = 256
FIRST_USER = 60.0  # seconds an owner waits for its first user
READY = 120.0


class SharedTensor(dlpack.DeviceTensor):
    """A view into the shared copy: the program using it never frees it."""

    def free(self) -> None:
        self.address = 0


SOCKET_PATH = 100  # AF_UNIX names are limited to about 108 bytes


def spec_of(source: str | Path, names: list[str] | None, dtype: str | None, device: str) -> dict[str, Any]:
    path = Path(source).resolve()
    stat = path.stat()
    return {"file": str(path), "size": stat.st_size, "mtime": stat.st_mtime_ns, "names": names, "dtype": dtype, "device": device}


def address_of(spec: dict[str, Any]) -> str:
    """One owner per file content, choice of tensors and device."""
    key = hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:24]
    if sys.platform == "win32":
        return rf"\\.\pipe\av-driver-share-{hashlib.sha256(str(driver_home()).encode()).hexdigest()[:8]}-{key}"
    return socket_path("share", key)


def socket_path(kind: str, key: str) -> str:
    """Where a local socket of the Driver folder's `kind` goes; POSIX only."""
    folder = driver_home() / kind
    if len(os.fsencode(folder / f"{key}.sock")) > SOCKET_PATH:
        folder = _short_folder()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    return str(folder / f"{key}.sock")


def _short_folder() -> Path:
    """For a Driver folder too deep for a socket name: a private folder in the temporary directory, one per Driver folder."""
    owner = os.getuid() if hasattr(os, "getuid") else 0
    home = hashlib.sha256(str(driver_home()).encode()).hexdigest()[:8]
    folder = Path(tempfile.gettempdir()) / f"av-share-{owner}-{home}"
    folder.mkdir(exist_ok=True, mode=0o700)
    found = os.lstat(folder)
    if hasattr(os, "getuid") and (not stat.S_ISDIR(found.st_mode) or found.st_uid != owner or found.st_mode & 0o077):
        raise DriverError("access_denied", f"{folder} belongs to someone else or is open to others; remove it")
    return folder


def secret() -> bytes:
    """What a program needs to talk to an owner: a random value only this user can read."""
    path = driver_home() / "share-secret"
    try:
        return path.read_bytes()
    except FileNotFoundError:
        pass
    driver_home().mkdir(parents=True, exist_ok=True)
    try:
        handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        time.sleep(0.05)
        return path.read_bytes()
    with os.fdopen(handle, "wb") as out:
        value = secrets.token_bytes(32)
        out.write(value)
    return value


class Owner:
    """Loads the model into one allocation and serves handles to it until nobody uses it."""

    def __init__(self, spec: dict[str, Any], session: Session, first_user: float = FIRST_USER) -> None:
        self.session = session
        loaded = loader.load_safetensors(spec["file"], spec["device"], spec["names"], spec["dtype"])
        layout, at = [], 0
        for name, tensor in loaded.items():
            data = tensor.tobytes() if isinstance(tensor, dlpack.DeviceTensor) else None
            assert data is not None, "the owner loads without PyTorch"
            layout.append({"name": name, "dtype": tensor.dtype, "shape": list(tensor.shape), "offset": at, "size": len(data),
                           "digest": hashlib.sha256(data).hexdigest()})
            at += (len(data) + ALIGN - 1) // ALIGN * ALIGN
        self.arena = session.alloc(max(1, at))
        for entry, tensor in zip(layout, loaded.values()):
            if entry["size"]:
                session.write(self.arena + entry["offset"], tensor.tobytes())
            tensor.free()
        self.message = {"handle": session.export(self.arena).hex(), "tensors": layout}
        self.state = share.NEW
        self.lock = threading.Lock()
        self.ended = threading.Event()
        self.listening = threading.Event()  # set once programs can connect
        self.first_user = first_user
        self._attachments = itertools.count(1)

    def _serve_one(self, connection: Connection, listener: Listener) -> None:
        user = 0  # one per connection: one program may hold the model twice
        try:
            int(connection.recv()["pid"])
            with self.lock:
                user = next(self._attachments)
                self.state, joined = share.join(self.state, user)
            connection.send(self.message if joined else {"gone": True})
            while joined:
                connection.recv()  # only the end of the connection matters: it ends when the program does
        except (EOFError, OSError, KeyError, TypeError, ValueError):
            pass
        finally:
            connection.close()
            with self.lock:
                self.state = share.leave(self.state, user)
                freed = self.state[1]
            if freed:
                self.end(listener)

    def end(self, listener: Listener) -> None:
        if not self.ended.is_set():
            self.ended.set()
            try:  # wakes the accepting thread
                Client(listener.address, authkey=self._key).close()
            except (OSError, EOFError):
                pass

    def serve(self, address: str, key: bytes) -> None:
        self._key = key
        with Listener(address, backlog=16, authkey=key) as listener:  # several programs may arrive at once
            self.listening.set()
            def nobody_came() -> None:
                with self.lock:
                    unused = not self.state[0] and not self.state[1]
                    if unused:
                        self.state = (self.state[0], True)
                if unused:
                    self.end(listener)

            timer = threading.Timer(self.first_user, nobody_came)
            timer.daemon = True
            timer.start()
            while not self.ended.is_set():
                try:
                    connection = listener.accept()
                except (OSError, EOFError):  # pragma: no cover - a caller that drops during the handshake; a race
                    continue
                if self.ended.is_set():
                    connection.close()
                    break
                threading.Thread(target=self._serve_one, args=(connection, listener), daemon=True).start()
            timer.cancel()
        self.session.free(self.arena)


class SharedModel:
    """`tensors` are read-only views; `shared` is False when this card or system cannot share and the program has its own copy."""

    def __init__(self, tensors: dict[str, Any], shared: bool, reason: str = "", session: Session | None = None,
                 arena: int = 0, connection: Any = None, digests: dict[str, str] | None = None) -> None:
        self.tensors, self.shared, self.reason = tensors, shared, reason
        self.session, self.arena, self.connection, self.digests = session, arena, connection, digests or {}

    def verify(self) -> None:
        """Raises when a tensor no longer is what was loaded (another program wrote into the shared copy)."""
        for name, digest in self.digests.items():
            if hashlib.sha256(self.tensors[name].tobytes()).hexdigest() != digest:
                raise DriverError("integrity_failed", f"the shared tensor '{name}' was changed: load the model again")

    def close(self) -> None:
        if self.connection is not None:
            for tensor in self.tensors.values():
                tensor.free()
            if self.session is not None and self.arena:
                self.session.close_exported(self.arena)
            self.connection.close()
            self.connection = None

    def __enter__(self) -> SharedModel:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def attach(address: str, key: bytes, session: Session) -> SharedModel | None:
    """Joins a running owner; None when there is none (or it is just ending)."""
    try:
        connection = Client(address, authkey=key)
        connection.send({"pid": os.getpid()})
        message = connection.recv()
    except (OSError, EOFError):
        return None
    if "handle" not in message:
        connection.close()
        return None
    try:
        arena = session.open_exported(bytes.fromhex(message["handle"]))
    except DriverError:
        connection.close()
        raise
    tensors = {e["name"]: SharedTensor(session, arena + e["offset"], e["dtype"], tuple(e["shape"]), e["size"])
               for e in message["tensors"]}
    return SharedModel(tensors, True, session=session, arena=arena, connection=connection,
                       digests={e["name"]: e["digest"] for e in message["tensors"]})


def start_owner(spec: dict[str, Any]) -> subprocess.Popen[Any]:
    folder = driver_home() / "share"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder / f"spec-{secrets.token_hex(8)}.json"
    atomic_write_json(path, spec)
    detach = ({"creationflags": 0x00000200 | 0x08000000} if sys.platform == "win32" else {"start_new_session": True})
    return subprocess.Popen([sys.executable, "-m", "av_driver.accel.sharing", str(path)], stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **detach)  # type: ignore[call-overload]


def open_shared(source: str | Path, device: str = "cuda:0", names: list[str] | None = None, dtype: str | None = None) -> SharedModel:
    """The model of a local safetensors file, shared with other programs of this user that open it the same way."""
    session = loader.session_for(device)
    if session is None:
        return SharedModel(loader.load_safetensors(source, device, names, dtype), False, "the processor needs no sharing")
    spec = spec_of(source, names, dtype, device)
    address, key = address_of(spec), secret()
    try:
        found = attach(address, key, session)
        if found is None:
            owner = start_owner(spec)
            deadline = time.monotonic() + READY
            while found is None and time.monotonic() < deadline:
                time.sleep(0.05)
                found = attach(address, key, session)
                if owner.poll() not in (None, 0):
                    break
        if found is not None:
            return found
        reason = "the owner process did not start"
    except DriverError as error:
        reason = f"this system cannot share graphics memory between programs ({error})"
    return SharedModel(loader.load_safetensors(source, device, names, dtype), False, reason)


def main(argv: list[str]) -> int:
    path = Path(argv[0])
    spec = json.loads(path.read_text(encoding="utf-8"))
    path.unlink()
    loader._torch = lambda: None  # type: ignore[assignment]  # the owner holds raw memory, without PyTorch's allocator
    session = loader.session_for(spec["device"])
    if session is None:
        return 2
    address = address_of(spec)
    if sys.platform != "win32" and os.path.exists(address):
        os.unlink(address)  # left behind by an owner that was killed; a living one would have been joined
    try:
        Owner(spec, session).serve(address, secret())
    except OSError:  # another owner for the same model started at the same moment
        return 0
    finally:
        loader.close_sessions()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
