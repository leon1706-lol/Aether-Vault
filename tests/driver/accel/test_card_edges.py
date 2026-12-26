"""Small paths of the card code, with stand-ins: no graphics card is needed."""
from __future__ import annotations

import json
import struct
import threading
import time
from types import SimpleNamespace

import pytest

from av_driver.accel import control, cuda, loader, saving, sharing
from av_driver.errors import DriverError


def test_the_model_address_is_a_pipe_on_windows_and_a_socket_elsewhere(monkeypatch):
    monkeypatch.setattr(control.sys, "platform", "win32")
    assert control._address("m").startswith("\\\\.\\pipe\\av-driver-model-")
    monkeypatch.setattr(control, "socket_path", lambda kind, key: f"/run/{kind}/{key}")
    monkeypatch.setattr(control.sys, "platform", "linux")
    assert control._address("m").startswith("/run/models/")


def test_the_listening_ends_at_the_caller_that_arrives_after_the_close():
    served = control.Controller.__new__(control.Controller)
    served.closed = threading.Event()
    entered = []

    class Connection:
        def __enter__(self):
            entered.append(True)
            return self

        def __exit__(self, *exc):
            return False

    class Arriving:
        def accept(self):
            served.closed.set()
            return Connection()

    served.listener = Arriving()
    served._serve()
    assert entered == [True]


def test_what_the_driver_says_about_a_card_is_passed_on_and_events_are_let_go():
    calls = []

    def check(name, *args):
        calls.append(name)
        if name == "cuDeviceGetPCIBusId":
            args[0].value = b"0000:0A:00.0"

    session = cuda.CudaSession.__new__(cuda.CudaSession)
    session.lib, session._device, session._use = SimpleNamespace(check=check), 0, lambda: None
    assert session.pci_bus() == "0000:0a:00.0"
    session._events, session._streams, session._allocated, session._pinned = [1, 2], [], {}, {}
    try:
        session.close()
    except AttributeError:
        pass  # what else a real session would free is not stood in for
    assert calls.count("cuEventDestroy_v2") == 2


def test_offsets_outside_the_file_are_refused(tmp_path):
    header = json.dumps({"w": {"dtype": "U8", "shape": [9], "data_offsets": [0, 9]}}).encode()
    path = tmp_path / "bad.safetensors"
    path.write_bytes(struct.pack("<Q", len(header)) + header + b"ab")
    with pytest.raises(DriverError, match="not a readable safetensors file"):
        loader.load_safetensors(path, "cpu")


def test_a_slow_consumer_holds_the_prefetch_back_without_losing_a_batch():
    ready = loader.DeviceLoader([1, 2, 3, 4], device="cpu", prefetch=1)
    seen = []
    for item in ready:
        time.sleep(0.25)
        seen.append(item)
    assert seen == [1, 2, 3, 4]


def test_values_held_as_bytes_are_taken_as_they_are():
    assert saving.snapshot({"a": ("U8", (1,), b"x")}) == {"a": ("U8", (1,), b"x")}


def test_an_owner_that_cannot_wake_its_listener_still_ends(monkeypatch):
    owner = sharing.Owner.__new__(sharing.Owner)
    owner.ended, owner._key = threading.Event(), b"k"

    def refused(*args, **kwargs):
        raise OSError("gone")

    monkeypatch.setattr(sharing, "Client", refused)
    owner.end(SimpleNamespace(address="nowhere"))
    assert owner.ended.is_set()
