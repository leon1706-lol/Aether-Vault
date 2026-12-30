"""Who can reach the runtime: a socket only its owner can open, or a pipe with an owner-only access list."""
from __future__ import annotations

import os
import stat
import sys
import threading
from pathlib import Path

import pytest

from av_driver.core import transport

WINDOWS = sys.platform == "win32"


def serving(directory, handle):
    listener = transport.Listener(directory, handle)
    thread = threading.Thread(target=listener.serve_forever, daemon=True)
    thread.start()
    return listener, thread


def stop(listener, thread):
    listener.shutdown()
    listener.server_close()
    thread.join(5)
    assert not thread.is_alive()


def echo(stream):
    while True:
        data = stream.recv(65536)
        if not data:
            return
        stream.sendall(data)


def read(stream, count):
    data = b""
    while len(data) < count:
        chunk = stream.recv(count - len(data))
        assert chunk
        data += chunk
    return data


def test_many_callers_at_once_get_their_own_bytes(tmp_path):
    listener, thread = serving(tmp_path / "run", echo)
    wrong: list[int] = []
    answered: list[int] = []  # a caller that dies must not pass for one that was answered

    def caller(number):
        link = transport.connect(listener.address, 10)
        try:
            sent = bytes([number]) * 200_000
            sender = threading.Thread(target=link.sendall, args=(sent,))
            sender.start()
            if read(link, len(sent)) != sent:
                wrong.append(number)
            answered.append(number)
            sender.join(10)
        finally:
            link.close()

    callers = [threading.Thread(target=caller, args=(n,)) for n in range(64)]
    for one in callers:
        one.start()
    for one in callers:
        one.join(30)
    stop(listener, thread)
    assert len(answered) == 64 and not wrong and not any(one.is_alive() for one in callers)


@pytest.mark.skipif(sys.platform == "win32", reason="a Unix socket's queue; the pipe has its own wait")
def test_a_full_queue_is_waited_for_until_the_time_is_up(monkeypatch):
    class Busy:
        refusals, closed = 2, False

        def settimeout(self, seconds):
            pass

        def connect(self, address):
            if self.refusals:
                self.refusals -= 1
                raise BlockingIOError(11, "Resource temporarily unavailable")

        def close(self):
            self.closed = True

    link = Busy()
    monkeypatch.setattr(transport.socket, "socket", lambda *a: link)
    assert transport.connect("ipc.sock", 5) is link and not link.refusals and not link.closed
    link.refusals = 10**9
    with pytest.raises(BlockingIOError):
        transport.connect("ipc.sock", 0.03)
    assert link.closed


def test_a_silent_end_times_out_and_a_gone_listener_refuses(tmp_path):
    listener, thread = serving(tmp_path / "run", lambda stream: stream.recv(1))
    link = transport.connect(listener.address, 5)
    link.settimeout(0.2)
    with pytest.raises(OSError):
        link.recv(1)
    link.close()
    stop(listener, thread)
    with pytest.raises(OSError):
        transport.connect(listener.address, 1)


def test_a_listener_that_never_served_closes_cleanly(tmp_path):
    listener = transport.Listener(tmp_path / "run", echo)
    listener.server_close()
    listener.server_close() if WINDOWS else None


@pytest.mark.skipif(not WINDOWS, reason="named pipes are the Windows transport")
def test_the_pipe_lets_only_this_user_in_and_only_local_names_are_dialled(tmp_path):
    import ctypes
    from ctypes import wintypes

    listener, thread = serving(tmp_path / "run", echo)
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    link = transport.connect(listener.address, 5)
    descriptor, text = ctypes.c_void_p(), wintypes.LPWSTR()
    advapi.GetSecurityInfo.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.DWORD] + [ctypes.c_void_p] * 5
    advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(wintypes.LPWSTR), ctypes.c_void_p]
    assert advapi.GetSecurityInfo(link._handle, 6, 4, None, None, None, None, ctypes.byref(descriptor)) == 0  # kernel object, DACL
    assert advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW(descriptor, 1, 4, ctypes.byref(text), None)
    link.close()
    stop(listener, thread)
    assert str(text.value).startswith("D:P(") and str(text.value).count("(") == 1, text.value  # one entry, nothing inherited

    # Windows names some accounts by an alias (the built-in administrator is "LA"), so the expectation goes the same way.
    advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    expected, spelled = ctypes.c_void_p(), wintypes.LPWSTR()
    assert advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(f"D:P(A;;FA;;;{transport.current_user_sid()})", 1,
                                                                       ctypes.byref(expected), None)
    assert advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW(expected, 1, 4, ctypes.byref(spelled), None)
    assert text.value == spelled.value
    for foreign in ("\\\\other-pc\\pipe\\av-driver-x", "\\\\.\\pipe\\something", "C:/file"):
        with pytest.raises(OSError, match="not a pipe of the Driver"):
            transport.connect(foreign, 1)


@pytest.mark.skipif(WINDOWS, reason="Unix sockets")
def test_the_socket_is_private_and_another_user_is_turned_away(tmp_path, monkeypatch):
    listener, thread = serving(tmp_path / "run", echo)
    found = os.stat(listener.address)
    assert stat.S_IMODE(found.st_mode) == 0o600 and stat.S_IMODE(os.stat(Path(listener.address).parent).st_mode) == 0o700
    monkeypatch.setattr(transport, "peer_uid", lambda sock: os.getuid() + 1)
    link = transport.connect(listener.address, 5)
    assert link.recv(1) == b""  # closed before anything was read
    link.close()
    stop(listener, thread)
    assert not os.path.exists(listener.address)


@pytest.mark.skipif(WINDOWS, reason="Unix sockets")
def test_a_path_too_long_for_a_socket_moves_to_a_private_folder(tmp_path, monkeypatch):
    deep = tmp_path / ("d" * 90) / "run"
    short = tmp_path / "t"
    short.mkdir()
    monkeypatch.setattr(transport.tempfile, "gettempdir", lambda: str(short))
    path = transport.socket_path(deep)
    assert path.parent == short / f"av-driver-{os.getuid()}" and stat.S_IMODE(os.stat(path.parent).st_mode) == 0o700
    path.parent.rmdir()
    path.parent.symlink_to(tmp_path)
    with pytest.raises(OSError, match="somebody else"):
        transport.socket_path(deep)


@pytest.mark.skipif(not WINDOWS, reason="named pipes are the Windows transport")
def test_a_busy_pipe_is_tried_again(monkeypatch):
    answers = [transport._PIPE_BUSY, None]

    def create(*args):
        if code := answers.pop(0):
            raise OSError(22, "busy", None, code)
        return 0

    monkeypatch.setattr(transport._winapi, "CreateFile", create)
    monkeypatch.setattr(transport, "PipeStream", lambda handle: type("S", (), {"settimeout": lambda self, t: None})())
    assert transport.connect(transport.PIPE_PREFIX + "x", 5) is not None and answers == []
