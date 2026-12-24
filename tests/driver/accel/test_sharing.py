"""One owner per model, counting its users through their connections."""
from __future__ import annotations

import json
import os
import sys
import threading
import time

import pytest

from av_driver.accel import backend, loader, sharing
from av_driver.errors import DriverError
from tests.driver.accel.test_pipeline import model_file

TENSORS = {"a": ("F32", [100]), "b": ("I64", [3]), "none": ("F32", [0])}


@pytest.fixture
def card(monkeypatch):
    loader.close_sessions()
    session = backend.StandinSession()
    loader._sessions[("standin", 0)] = session
    monkeypatch.setattr(loader, "_torch", lambda: None)
    yield session
    loader._sessions.clear()


def run_owner(spec, session, first_user=30.0):
    owner = sharing.Owner(spec, session, first_user)
    address = sharing.address_of(spec)
    thread = threading.Thread(target=owner.serve, args=(address, sharing.secret()), daemon=True)
    thread.start()
    if sys.platform != "win32":  # a socket that is not there yet refuses, and the test would talk to nobody
        deadline = time.monotonic() + 20
        while not os.path.exists(address) and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(0.05)
    return owner, thread


def wait_for(check):
    deadline = time.monotonic() + 20
    while not check() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert check()


def test_users_share_one_copy_and_the_owner_ends_with_the_last(tmp_path, card):
    expected = model_file(tmp_path / "m.safetensors", TENSORS)
    spec = sharing.spec_of(tmp_path / "m.safetensors", None, None, "standin")
    owner, thread = run_owner(spec, card)
    before = card.free_bytes()
    address, key = sharing.address_of(spec), sharing.secret()
    first = sharing.attach(address, key, card)
    wait_for(lambda: owner.state[0])
    second = sharing.attach(address, key, card)
    assert first and second and first.shared and card.free_bytes() == before  # no second copy
    assert {n: t.tobytes() for n, t in first.tensors.items()} == expected
    first.verify()
    card.write(first.tensors["a"].address, b"XXXX")
    with pytest.raises(DriverError, match="was changed"):
        second.verify()
    with first:
        pass
    first.close()
    assert thread.is_alive()
    with second:
        pass
    thread.join(20)
    assert not thread.is_alive() and card.free_bytes() == card.total
    assert sharing.attach(address, key, card) is None


def test_an_owner_nobody_joins_ends_and_junk_does_not_stop_it(tmp_path, card):
    model_file(tmp_path / "m.safetensors", TENSORS)
    spec = sharing.spec_of(tmp_path / "m.safetensors", ["a"], None, "standin")
    owner, thread = run_owner(spec, card, first_user=1.0)
    from multiprocessing.connection import Client

    junk = Client(sharing.address_of(spec), authkey=sharing.secret())
    junk.send("not a request")
    junk.close()
    thread.join(20)
    assert not thread.is_alive() and owner.state[1]


def test_the_owner_answers_a_late_user_that_the_copy_is_gone(tmp_path, card, monkeypatch):
    model_file(tmp_path / "m.safetensors", TENSORS)
    spec = sharing.spec_of(tmp_path / "m.safetensors", None, None, "standin")
    owner, thread = run_owner(spec, card)
    owner.state = (frozenset(), True)
    assert sharing.attach(sharing.address_of(spec), sharing.secret(), card) is None
    thread.join(20)
    assert not thread.is_alive()


def test_open_shared_starts_an_owner_once_and_falls_back(tmp_path, card, monkeypatch):
    expected = model_file(tmp_path / "m.safetensors", TENSORS)
    started = []

    class Process:
        def __init__(self, code=None):
            self.code = code

        def poll(self):
            return self.code

    def start(spec):
        started.append(run_owner(spec, card))
        return Process()

    monkeypatch.setattr(sharing, "start_owner", start)
    one = sharing.open_shared(tmp_path / "m.safetensors", "standin")
    two = sharing.open_shared(tmp_path / "m.safetensors", "standin")
    assert one.shared and two.shared and len(started) == 1
    one.close()
    two.close()
    started[0][1].join(20)

    monkeypatch.setattr(sharing, "start_owner", lambda spec: Process(1))
    alone = sharing.open_shared(tmp_path / "m.safetensors", "standin")
    assert not alone.shared and "did not start" in alone.reason and alone.tensors["a"].tobytes() == expected["a"]
    alone.close()

    def refused(address, key, session):
        raise DriverError("driver_required", "cuIpcOpenMemHandle failed")

    monkeypatch.setattr(sharing, "attach", refused)
    assert "cannot share" in sharing.open_shared(tmp_path / "m.safetensors", "standin").reason
    assert not sharing.open_shared(tmp_path / "m.safetensors", "cpu").shared


def test_a_card_that_cannot_open_the_handle_says_so(tmp_path, card, monkeypatch):
    model_file(tmp_path / "m.safetensors", TENSORS)
    spec = sharing.spec_of(tmp_path / "m.safetensors", None, None, "standin")
    owner, thread = run_owner(spec, card)

    def cannot(handle):
        raise DriverError("driver_required", "invalid handle")

    monkeypatch.setattr(card, "open_exported", cannot)
    with pytest.raises(DriverError, match="invalid handle"):
        sharing.attach(sharing.address_of(spec), sharing.secret(), card)
    thread.join(20)
    assert not thread.is_alive()


def test_the_owner_program(tmp_path, card, monkeypatch):
    model_file(tmp_path / "m.safetensors", TENSORS)
    spec = sharing.spec_of(tmp_path / "m.safetensors", None, None, "standin")
    served = []
    monkeypatch.setattr(sharing.Owner, "serve", lambda self, address, key: served.append(address))
    if sys.platform != "win32":
        open(sharing.address_of(spec), "w").close()
    (tmp_path / "spec.json").write_text(json.dumps(spec))
    assert sharing.main([str(tmp_path / "spec.json")]) == 0 and served == [sharing.address_of(spec)]
    assert not (tmp_path / "spec.json").exists()

    def taken(self, address, key):
        raise OSError("in use")

    monkeypatch.setattr(sharing.Owner, "serve", taken)
    loader._sessions[("standin", 0)] = backend.StandinSession()
    (tmp_path / "spec.json").write_text(json.dumps(spec))
    assert sharing.main([str(tmp_path / "spec.json")]) == 0
    (tmp_path / "spec.json").write_text(json.dumps({**spec, "device": "cpu"}))
    assert sharing.main([str(tmp_path / "spec.json")]) == 2


def test_the_secret_is_made_once_and_owners_are_started_apart(tmp_path, monkeypatch):
    first = sharing.secret()
    assert len(first) == 32 and sharing.secret() == first
    if os.name == "posix":
        assert (sharing.driver_home() / "share-secret").stat().st_mode & 0o077 == 0
    calls = []
    monkeypatch.setattr(sharing.subprocess, "Popen", lambda args, **kw: calls.append((args, kw)))
    sharing.start_owner({"file": "x"})
    args, kwargs = calls[0]
    assert args[1:3] == ["-m", "av_driver.accel.sharing"] and json.loads(open(args[3]).read())["file"] == "x"
    assert ("creationflags" in kwargs) == (sys.platform == "win32")


def test_a_deep_driver_folder_still_gets_a_usable_socket_name(tmp_path, monkeypatch):
    if sys.platform == "win32":
        pytest.skip("Windows uses a named pipe")
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path / ("d" * 120)))
    address = sharing.address_of({"file": "x"})
    assert len(address) <= sharing.SOCKET_PATH and os.stat(os.path.dirname(address)).st_mode & 0o077 == 0
