"""`av driver model`: a running program's named session can be listed, switched and released from outside."""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from multiprocessing.connection import AuthenticationError, Client

import pytest
from click.testing import CliRunner

from av_cli import main
from av_driver.accel import control, loader, models
from av_driver.accel.sharing import secret
from av_driver.errors import DriverError
from tests.driver.accel.test_models import commit

torch = pytest.importorskip("torch")


def av(*args, code=0):
    result = CliRunner().invoke(main.cli, ["--output", "json", "driver", "model", *args])
    assert result.exit_code == code, (result.output, result.exception)
    return json.loads(result.output)


@pytest.fixture
def versions(tmp_path, monkeypatch):
    loader.close_sessions()
    yield commit(tmp_path, monkeypatch, [{"w": torch.ones(4), "b": torch.ones(2)}, {"w": torch.zeros(4), "b": torch.ones(2)}])
    loader.close_sessions()


def test_list_switch_release_from_the_command_line(tmp_path, versions):
    one, two = versions
    assert av("list")["data"]["sessions"] == []
    session = models.open_model(str(tmp_path), "m.safetensors", one, "standin", name="infer")
    try:
        row, = av("list")["data"]["sessions"]
        assert row["name"] == "infer" and row["ref"] == one and row["path"] == "m.safetensors"
        assert av("switch", "infer", "--ref", two)["data"]["loaded"] == 1
        assert session.ref == two and av("list")["data"]["sessions"][0]["ref"] == two
        assert av("switch", "infer", "--ref", "nothing", code=15)["ok"] is False
        assert session.usable  # a bad ref changes nothing
        av("release", "infer")
        with pytest.raises(DriverError, match="not complete"):
            session.tensors  # noqa: B018
        assert av("switch", "infer", "--ref", one)["data"]["loaded"] == 2
        text = CliRunner().invoke(main.cli, ["driver", "model", "list"]).output
        assert "infer" in text and "m.safetensors" in text
        assert "kept" in CliRunner().invoke(main.cli, ["driver", "model", "switch", "infer", "--ref", two]).output
        assert "free" in CliRunner().invoke(main.cli, ["driver", "model", "release", "infer"]).output
        with pytest.raises(DriverError, match="running already"):
            models.open_model(str(tmp_path), "m.safetensors", one, "standin", name="infer")
        with pytest.raises(DriverError, match="unknown request"):
            control.ask("infer", {"do": "dance"})
        with pytest.raises(DriverError, match="KeyError"):
            control.ask("infer", {})
        with pytest.raises((AuthenticationError, OSError, EOFError)):
            Client(session._controller.address, authkey=b"wrong")
        assert control.ask("infer", {"do": "release"}) == {"released": "infer"}  # still listening
    finally:
        session.close()
    session.close()
    assert av("list")["data"]["sessions"] == []
    assert "No program" in CliRunner().invoke(main.cli, ["driver", "model", "list"]).output


def test_bad_names_dead_programs_and_silent_ones(tmp_path, versions):
    assert av("switch", "nobody", "--ref", "x", code=15)["error"]["code"] == "validation"
    for bad in ("", "../x", ".hidden", "a b"):
        with pytest.raises(DriverError, match="not a session name"):
            control.ask(bad, {"do": "release"})
    folder = control._folder()
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    (folder / "old.json").write_text(json.dumps({"name": "old", "pid": dead.pid, "address": "x"}))
    (folder / "junk.json").write_text("{")
    assert control.sessions() == [] and not list(folder.glob("*.json"))
    address = control._address("gone")
    import os

    (folder / "gone.json").write_text(json.dumps({"name": "gone", "pid": os.getpid(), "address": address, "ref": "r",
                                                  "device": "cpu"}))
    secret()
    with pytest.raises(DriverError, match="does not answer"):
        control.ask("gone", {"do": "release"})


def test_a_silent_caller_and_a_busy_program_are_given_up_on(tmp_path, versions, monkeypatch):
    one, two = versions
    monkeypatch.setattr(control, "REQUEST_WAIT", 0.2)
    session = models.open_model(str(tmp_path), "m.safetensors", one, "standin", name="slow")
    try:
        with Client(session._controller.address, authkey=secret()):  # connects and says nothing
            assert control.ask("slow", {"do": "release"}) == {"released": "slow"}
        monkeypatch.setattr(control, "ANSWER_WAIT", 0.2)
        monkeypatch.setattr(session, "switch", lambda ref: threading.Event().wait(1.0) or {})
        with pytest.raises(DriverError, match="no answer within"):
            control.ask("slow", {"do": "switch", "ref": two})
    finally:
        began = time.monotonic()
        session.close()  # while the program is still busy with that request: must not hang
        assert time.monotonic() - began < 8 and not session._controller
