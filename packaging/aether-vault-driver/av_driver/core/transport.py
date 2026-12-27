"""The runtime's local transport: a Unix socket only its owner can open, checked against the caller's user id, or on Windows a
named pipe with an owner-only access list that refuses remote clients. The signed protocol on top is `ipc`."""
from __future__ import annotations

import hashlib
import os
import secrets
import socket
import socketserver
import struct
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

PIPE_PREFIX = "\\\\.\\pipe\\av-driver-"
SOCKET_PATH_LIMIT = 100  # `sun_path` holds 104 to 108 bytes, depending on the system

Handle = Callable[[Any], None]  # serves one connection: `recv`, `sendall`, `settimeout`


if sys.platform == "win32":
    import _winapi
    import ctypes
    from ctypes import wintypes

    _REJECT_REMOTE = 0x00000008
    _FIRST_INSTANCE = 0x00080000
    _IDENTIFY_ONLY = 0x00100000 | 0x00010000  # a server that is not the runtime cannot act as the client
    _PIPE_BUSY = 231

    class _Attributes(ctypes.Structure):
        _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", wintypes.BOOL)]

    def current_user_sid() -> str:
        advapi, kernel = ctypes.WinDLL("advapi32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        advapi.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
        kernel.LocalFree.argtypes = [ctypes.c_void_p]
        token = wintypes.HANDLE()
        if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x0008, ctypes.byref(token)):  # TOKEN_QUERY
            raise ctypes.WinError(ctypes.get_last_error())  # pragma: no cover - a process can always query itself
        try:
            size = wintypes.DWORD()
            advapi.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))  # TokenUser
            buffer = ctypes.create_string_buffer(size.value)
            if not advapi.GetTokenInformation(token, 1, buffer, size, ctypes.byref(size)):
                raise ctypes.WinError(ctypes.get_last_error())  # pragma: no cover - the size was just asked for
            text = wintypes.LPWSTR()
            sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]
            if not advapi.ConvertSidToStringSidW(sid, ctypes.byref(text)):
                raise ctypes.WinError(ctypes.get_last_error())  # pragma: no cover - a token holds a valid SID
            value = str(text.value)
            kernel.LocalFree(ctypes.cast(text, ctypes.c_void_p))
            return value
        finally:
            kernel.CloseHandle(token)

    def owner_only() -> _Attributes:
        """Security attributes that let this user in and nobody else. The descriptor lives as long as the process."""
        advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
        descriptor = ctypes.c_void_p()
        if not advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(f"D:P(A;;GA;;;{current_user_sid()})", 1,
                                                                           ctypes.byref(descriptor), None):
            raise ctypes.WinError(ctypes.get_last_error())  # pragma: no cover - the text is built here
        return _Attributes(ctypes.sizeof(_Attributes), descriptor, False)

    class PipeStream:
        """One end of a pipe with the three socket calls the protocol needs."""

        def __init__(self, handle: int) -> None:
            self._handle, self._timeout = handle, None

        def settimeout(self, seconds: float | None) -> None:
            self._timeout = seconds

        def _finish(self, pending: Any) -> int:
            wait = _winapi.INFINITE if self._timeout is None else int(self._timeout * 1000)
            if _winapi.WaitForSingleObject(pending.event, wait) != _winapi.WAIT_OBJECT_0:
                pending.cancel()
                _winapi.WaitForSingleObject(pending.event, _winapi.INFINITE)  # the buffer is ours again only now
                raise TimeoutError("timed out")
            return int(pending.GetOverlappedResult(True)[0])

        def recv(self, count: int) -> bytes:
            try:
                pending, _ = _winapi.ReadFile(self._handle, count, overlapped=True)
                self._finish(pending)
            except BrokenPipeError:
                return b""
            return bytes(pending.getbuffer() or b"")

        def sendall(self, data: bytes) -> None:
            view = memoryview(data)
            while view:
                pending, _ = _winapi.WriteFile(self._handle, view, overlapped=True)
                view = view[self._finish(pending):]

        def close(self) -> None:
            handle, self._handle = self._handle, 0
            if handle:
                _winapi.CloseHandle(handle)

    class Listener:
        def __init__(self, directory: Path, handle: Handle) -> None:
            self.address = PIPE_PREFIX + secrets.token_hex(16)
            self._handle, self._security = handle, owner_only()
            self._stopping, self._stopped = threading.Event(), threading.Event()
            self._stopped.set()  # nothing to wait for until it serves
            self._next = self._create(first=True)

        def _create(self, first: bool = False) -> int:
            return int(_winapi.CreateNamedPipe(
                self.address, _winapi.PIPE_ACCESS_DUPLEX | _winapi.FILE_FLAG_OVERLAPPED | (_FIRST_INSTANCE if first else 0),
                _winapi.PIPE_WAIT | _REJECT_REMOTE, _winapi.PIPE_UNLIMITED_INSTANCES,
                65536, 65536, 0, ctypes.addressof(self._security)))

        def _serve(self, stream: PipeStream) -> None:
            try:
                self._handle(stream)
            finally:
                stream.close()

        def serve_forever(self, poll_interval: float = 0.2) -> None:
            self._stopped.clear()
            try:
                while not self._stopping.is_set():
                    try:
                        pending = _winapi.ConnectNamedPipe(self._next, overlapped=True)
                        while _winapi.WaitForSingleObject(pending.event, int(poll_interval * 1000)) != _winapi.WAIT_OBJECT_0:
                            if self._stopping.is_set():
                                pending.cancel()
                                return
                        pending.GetOverlappedResult(True)
                    except OSError:  # a caller that left before it was taken
                        _winapi.CloseHandle(self._next)
                        self._next = self._create()
                        continue
                    stream, self._next = PipeStream(self._next), self._create()
                    threading.Thread(target=self._serve, args=(stream,), daemon=True).start()
            finally:
                self._stopped.set()

        def shutdown(self) -> None:
            self._stopping.set()
            self._stopped.wait()

        def server_close(self) -> None:
            handle, self._next = self._next, 0
            if handle:
                _winapi.CloseHandle(handle)

    def connect(address: str, timeout: float) -> Any:
        if not address.startswith(PIPE_PREFIX):
            raise OSError("the recorded address is not a pipe of the Driver on this computer")
        deadline = time.monotonic() + timeout
        while True:
            try:
                handle = _winapi.CreateFile(address, _winapi.GENERIC_READ | _winapi.GENERIC_WRITE, 0, _winapi.NULL,
                                            _winapi.OPEN_EXISTING, _winapi.FILE_FLAG_OVERLAPPED | _IDENTIFY_ONLY, _winapi.NULL)
                break
            except OSError as error:
                if error.winerror != _PIPE_BUSY or time.monotonic() > deadline:
                    raise
                time.sleep(0.01)
        stream = PipeStream(handle)
        stream.settimeout(timeout)
        return stream

else:

    def peer_uid(sock: socket.socket) -> int:
        if hasattr(socket, "SO_PEERCRED"):
            return int(struct.unpack("iII", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1])
        # BSD and macOS: `struct xucred` from LOCAL_PEERCRED starts with a version and the user id.
        return int(struct.unpack_from("II", sock.getsockopt(0, 1, 76))[1])  # pragma: no cover - macOS only

    def socket_path(directory: Path) -> Path:
        """In the run folder; a short per-user folder instead when that path does not fit into a socket address."""
        directory.mkdir(parents=True, exist_ok=True)
        os.chmod(directory, 0o700)
        path = directory / "ipc.sock"
        if len(os.fsencode(path)) <= SOCKET_PATH_LIMIT:
            return path
        short = Path(tempfile.gettempdir()) / f"av-driver-{os.getuid()}"
        short.mkdir(mode=0o700, exist_ok=True)
        found = os.lstat(short)
        if found.st_uid != os.getuid() or found.st_mode & 0o170000 != 0o040000:
            raise OSError(f"{short} belongs to somebody else")
        os.chmod(short, 0o700)
        return short / f"{hashlib.sha256(os.fsencode(directory)).hexdigest()[:24]}.sock"

    class Listener(socketserver.ThreadingUnixStreamServer):
        daemon_threads = True
        request_queue_size = 128  # callers that have connected and are not yet taken

        def __init__(self, directory: Path, handle: Handle) -> None:
            path = socket_path(directory)
            path.unlink(missing_ok=True)  # left by a runtime that is gone; the lock allows only one
            self.address, self._handle = str(path), handle
            super().__init__(self.address, socketserver.BaseRequestHandler)

        def server_bind(self) -> None:
            super().server_bind()
            os.chmod(self.address, 0o600)  # in a 0700 folder, so nobody gets in before this

        def verify_request(self, request: Any, client_address: Any) -> bool:
            return peer_uid(request) == os.getuid()

        def finish_request(self, request: Any, client_address: Any) -> None:
            self._handle(request)

        def server_close(self) -> None:
            super().server_close()
            Path(self.address).unlink(missing_ok=True)

    def connect(address: str, timeout: float) -> Any:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        deadline = time.monotonic() + timeout
        try:
            sock.settimeout(timeout)
            while True:
                try:
                    sock.connect(address)
                    break
                except BlockingIOError:  # Linux says at once that the queue is full instead of waiting for a place
                    if time.monotonic() > deadline:
                        raise
                    time.sleep(0.01)
        except OSError:
            sock.close()
            raise
        return sock
