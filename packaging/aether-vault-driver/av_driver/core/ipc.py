"""The runtime's wire protocol: length-prefixed JSON frames (the daemon's framing) over a user-only socket or pipe
(`transport`), every request
authenticated with a MAC over method, parameters, nonce and time, and every answer too (Lean model: `DriverIpcAuth`).

The secret lives in a file only the user can read. A process of another user cannot open the socket or pipe, could not make
a valid request if it did, and a process that is not the runtime cannot make a believable answer."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Callable

from av_sdk.storage import StorageError, frame_decode, frame_encode, user_runtime_dir

from av_driver.core import transport
from av_driver.core.files import atomic_write_json, driver_home, make_private
from av_driver.errors import TABLE, DriverError
from av_driver.rules import ipcauth

PROTOCOL = 1
WINDOW = 30  # seconds a request may differ from the runtime's clock
NONCE_CAP = 4096  # remembered nonces; a full memory refuses requests rather than forget one
CONNECTION_IDLE = 60.0  # seconds a connection may stay silent


def run_dir() -> Path:
    """Where the endpoint, secret and lock live: below `AV_DRIVER_HOME` when it is set (tests), else the per-user runtime folder."""
    if os.environ.get("AV_DRIVER_HOME"):
        return driver_home() / "run"
    return user_runtime_dir() / "driver"


def load_secret(create: bool = False) -> bytes:
    path = run_dir() / "secret"
    try:
        return bytes.fromhex(path.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        if not create:
            raise DriverError("driver_required", "the AV Driver runtime is not running") from None
    make_private(path.parent)
    value = secrets.token_bytes(32)
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(handle, "w", encoding="ascii") as out:
        out.write(value.hex())
    return value


def _body(method: str, params: dict[str, Any], nonce: int, ts: int) -> bytes:
    return f"{method}\n{json.dumps(params, sort_keys=True, separators=(',', ':'))}\n{nonce}\n{ts}".encode()


def sign_request(secret: bytes, method: str, params: dict[str, Any], nonce: int, ts: int) -> str:
    return hmac.new(secret, _body(method, params, nonce, ts), hashlib.sha256).hexdigest()


def sign_answer(secret: bytes, request_id: int, ok: bool, payload: Any) -> str:
    text = f"{request_id}\n{int(ok)}\n{json.dumps(payload, sort_keys=True, separators=(',', ':'))}".encode()
    return hmac.new(secret, text, hashlib.sha256).hexdigest()


Gate = Callable[[str, dict[str, Any], str], Callable[[Any], Any]]  # (method, params, token) -> how to cut the result
AGENT_FIELD = "_agent"  # in `params`, so the MAC covers it


class Method:
    """A published method: its handler, how long it may run, and whether an agent may call it."""

    def __init__(self, handler: Callable[[dict[str, Any]], Any], timeout: float = 30.0, agents: bool = False) -> None:
        self.handler, self.timeout, self.agents = handler, timeout, agents


class Server:
    def __init__(self, methods: dict[str, Method], secret: bytes, on_activity: Callable[[], None] = lambda: None,
                 gate: Gate | None = None) -> None:
        self.methods, self.secret, self.on_activity, self.gate = methods, secret, on_activity, gate
        self.seen: ipcauth.Seen = []
        self.seen_lock = threading.Lock()
        self.listener = transport.Listener(run_dir(), lambda stream: _Connection(self, stream).handle())

    @property
    def address(self) -> str:
        return str(self.listener.address)

    def serve_forever(self, poll_interval: float = 0.2) -> None:
        self.listener.serve_forever(poll_interval=poll_interval)

    def shutdown(self) -> None:
        self.listener.shutdown()

    def server_close(self) -> None:
        self.listener.server_close()

    def authorize(self, request: dict[str, Any]) -> str:
        """The verdict of the proven rule for one request; the nonce memory is updated atomically."""
        try:
            method, params = request["method"], request["params"]
            nonce, ts, mac = int(request["nonce"]), int(request["ts"]), str(request["mac"])
        except (KeyError, TypeError, ValueError):
            return "bad_mac"
        if not isinstance(method, str) or not isinstance(params, dict):
            return "bad_mac"
        good = hmac.compare_digest(mac, sign_request(self.secret, method, params, nonce, ts))
        with self.seen_lock:
            verdict, self.seen = ipcauth.decide(WINDOW, NONCE_CAP, self.seen, nonce, ts, int(time.time()), good)
        return verdict


class _Connection:
    def __init__(self, server: Server, stream: Any) -> None:
        self.server, self.request = server, stream

    def handle(self) -> None:
        self.request.settimeout(CONNECTION_IDLE)
        while True:
            try:
                request = frame_decode(self._read)
            except (StorageError, OSError):
                return
            if not isinstance(request, dict):
                return
            self.server.on_activity()
            answer = self._answer(request)
            try:
                self.request.sendall(frame_encode(answer))
            except OSError:
                return

    def _read(self, count: int) -> bytes:
        data = b""
        while len(data) < count:
            chunk = self.request.recv(count - len(data))
            if not chunk:
                raise OSError("closed")
            data += chunk
        return data

    def _answer(self, request: dict[str, Any]) -> dict[str, Any]:
        request_id = request.get("id", 0) if isinstance(request.get("id"), int) else 0
        raw = request.get("raw") is True
        verdict = self.server.authorize(request)
        if verdict != "accept":
            return self._sign({"ok": False, "id": request_id, "error": {"code": "auth_failed", "reason": verdict, "message": f"request refused: {verdict}"}}, raw)
        method = self.server.methods.get(request["method"])
        if method is None:
            return self._sign({"ok": False, "id": request_id, "error": {"code": "validation", "reason": "unknown_method", "message": f"unknown method {request['method']}"}}, raw)
        try:
            params = dict(request["params"])
            token = params.pop(AGENT_FIELD, None)
            if token is None:
                result = method.handler(params)
            else:  # an agent: only what the access rules allow
                if not method.agents or self.server.gate is None:
                    raise DriverError("access_denied", f"agents may not call {request['method']}")
                cut = self.server.gate(request["method"], params, str(token))
                result = cut(method.handler(params))
            return self._sign({"ok": True, "id": request_id, "result": result}, raw)
        except StorageError as error:
            return self._sign({"ok": False, "id": request_id, "error": {"code": error.code, "reason": error.reason, "message": str(error)}}, raw)
        except Exception as error:  # a handler bug must not take the runtime down
            return self._sign({"ok": False, "id": request_id, "error": {"code": "validation", "reason": "internal", "message": f"{type(error).__name__}: {error}"}}, raw)

    def _sign(self, answer: dict[str, Any], raw: bool = False) -> dict[str, Any]:
        """`raw`: send the signed text itself, so a client need not rebuild it byte for byte to check the MAC (the C ABI)."""
        payload = answer.get("result") if answer["ok"] else answer["error"]
        answer["mac"] = sign_answer(self.server.secret, answer["id"], answer["ok"], payload)
        if raw:
            answer.pop("result" if answer["ok"] else "error", None)
            answer["text"] = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return answer


def write_endpoint(address: str, pid: int, version: str) -> None:
    atomic_write_json(run_dir() / "endpoint.json", {"version": 1, "protocol": PROTOCOL, "address": address, "pid": pid, "driver": version, "started": time.time()})


def read_endpoint() -> dict[str, Any] | None:
    try:
        data = json.loads((run_dir() / "endpoint.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("address"), str) else None


class Client:
    """One connection to the runtime. Use `call`; it signs, sends, reads and checks the answer's MAC."""

    def __init__(self, timeout: float = 10.0) -> None:
        endpoint = read_endpoint()
        if endpoint is None:
            raise DriverError("driver_required", "the AV Driver runtime is not running")
        if endpoint.get("protocol") != PROTOCOL:
            raise DriverError("format_unsupported", f"the runtime speaks protocol {endpoint.get('protocol')}; this client speaks {PROTOCOL}")
        self.secret = load_secret()
        try:
            self.sock = transport.connect(endpoint["address"], timeout)
        except OSError as error:
            raise DriverError("driver_required", f"the AV Driver runtime did not answer: {error}") from error
        self.counter = 0

    def close(self) -> None:
        self.sock.close()

    def __enter__(self) -> "Client":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _read(self, count: int) -> bytes:
        data = b""
        while len(data) < count:
            chunk = self.sock.recv(count - len(data))
            if not chunk:
                raise OSError("closed")
            data += chunk
        return data

    def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        params = params or {}
        if os.environ.get("AV_AGENT_TOKEN"):
            params = {**params, AGENT_FIELD: os.environ["AV_AGENT_TOKEN"]}
        self.counter += 1
        nonce, ts = secrets.randbits(62), int(time.time())
        request = {"v": PROTOCOL, "id": self.counter, "method": method, "params": params, "nonce": nonce, "ts": ts,
                   "mac": sign_request(self.secret, method, params, nonce, ts)}
        try:
            self.sock.sendall(frame_encode(request))
            answer = frame_decode(self._read)
        except (OSError, StorageError) as error:
            raise DriverError("driver_required", f"the AV Driver runtime did not answer: {error}") from error
        payload = answer.get("result") if answer.get("ok") else answer.get("error")
        expected = sign_answer(self.secret, self.counter, bool(answer.get("ok")), payload)
        if answer.get("id") != self.counter or not hmac.compare_digest(str(answer.get("mac", "")), expected):
            raise DriverError("auth_failed", "the answer of the runtime did not carry a valid signature; it is not the AV Driver runtime")
        if not answer["ok"]:
            failure = payload if isinstance(payload, dict) else {}
            reason = str(failure.get("reason", ""))
            if failure.get("code") == "auth_failed":
                reason = "auth_failed"
            raise DriverError(reason if reason in TABLE else "validation", str(failure.get("message", "the runtime refused the request")))
        return payload
