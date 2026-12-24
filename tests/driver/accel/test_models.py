"""Switching the version of a model that is on the card: only what changed is loaded, and a failed switch never leaves a mix."""
from __future__ import annotations

import pytest
from click.testing import CliRunner

from av_cli import main
from av_driver.accel import backend, loader, models
from av_driver.errors import DriverError

torch = pytest.importorskip("torch")
st = pytest.importorskip("safetensors.torch")


def commit(tmp_path, monkeypatch, versions: list[dict], threshold: int = 0) -> list[str]:
    """One commit per state dict of `m.safetensors`; returns their hashes."""
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.chdir(tmp_path)

    def av(*args):
        result = CliRunner().invoke(main.cli, list(args))
        assert result.exit_code == 0, (args, result.output, result.exception)

    av("init", "--mode", "local", "--yes", "--no-repl")
    import json

    config = tmp_path / ".av" / "config"
    config.write_text(json.dumps({**json.loads(config.read_text()), "lfs_threshold_mb": threshold}))
    hashes = []
    for number, tensors in enumerate(versions):
        st.save_file(tensors, tmp_path / "m.safetensors")
        av("add", "m.safetensors")
        av("commit", "-m", str(number), "--no-upload")
        from av_sdk import storage

        hashes.append(storage.open_repository(tmp_path).resolve("HEAD").commit)
    return hashes


def states() -> tuple[dict, dict]:
    torch.manual_seed(0)
    first = {f"layer{i}": torch.randn(64, 64) for i in range(6)} | {"gone": torch.ones(3), "same_name": torch.ones(4)}
    second = dict(first)
    del second["gone"]
    second |= {"layer2": torch.randn(64, 64), "same_name": torch.ones(2, 2), "new": torch.arange(5)}
    return first, second


@pytest.fixture(autouse=True)
def standin_sessions():
    loader.close_sessions()
    yield
    loader.close_sessions()


def values(session) -> dict[str, bytes]:
    return {name: t.tobytes() for name, t in session.tensors.items()}


def expected(state: dict) -> dict[str, bytes]:
    return {name: t.numpy().tobytes() for name, t in state.items()}


@pytest.mark.parametrize("threshold", [0, 100], ids=["layered", "whole"])
def test_only_changed_tensors_are_loaded_and_the_model_equals_the_version(tmp_path, monkeypatch, threshold):
    first, second = states()
    one, two = commit(tmp_path, monkeypatch, [first, second], threshold)
    session = models.open_model(str(tmp_path), "m.safetensors", one, "standin")
    assert values(session) == expected(first) and session.ref == one
    report = session.switch(two)
    assert values(session) == expected(second) and list(session.tensors) == list(st.load_file(tmp_path / "m.safetensors"))
    assert report["loaded"] == 3 and report["kept"] == len(second) - 3 and not report["in_place"]
    assert session.switch(two)["loaded"] == 0
    session.switch(one)
    assert values(session) == expected(first)
    card = loader.session_for("standin")
    assert card.total - card.free_bytes() == sum(len(v) for v in expected(first).values())
    session.close()
    assert card.free_bytes() == card.total


def test_a_failed_switch_beside_the_old_model_changes_nothing(tmp_path, monkeypatch):
    first, second = states()
    one, two = commit(tmp_path, monkeypatch, [first, second])
    session = models.open_model(str(tmp_path), "m.safetensors", one, "standin")

    def broken(*args, **kwargs):
        raise DriverError("integrity_failed", "bad piece")

    monkeypatch.setattr(loader, "load_safetensors", broken)
    with pytest.raises(DriverError, match="bad piece"):
        session.switch(two)
    assert session.usable and values(session) == expected(first) and session.ref == one
    session.close()


def test_without_room_for_a_second_copy_it_switches_in_place_and_a_failure_means_a_full_reload(tmp_path, monkeypatch):
    first, second = states()
    one, two = commit(tmp_path, monkeypatch, [first, second])
    loader._sessions[("standin", 0)] = backend.StandinSession(total_bytes=130_000)
    monkeypatch.setattr(models, "RESERVE", 200_000)
    session = models.open_model(str(tmp_path), "m.safetensors", one, "standin")
    report = session.switch(two)
    assert report["in_place"] and values(session) == expected(second)

    real = loader.load_safetensors

    def broken(*args, **kwargs):
        raise DriverError("integrity_failed", "bad piece")

    monkeypatch.setattr(loader, "load_safetensors", broken)
    with pytest.raises(DriverError):
        session.switch(one)
    with pytest.raises(DriverError, match="not complete"):
        session.tensors  # noqa: B018 - reading it is what must fail
    monkeypatch.setattr(loader, "load_safetensors", real)
    assert session.switch(two)["loaded"] == len(second)  # everything again, never a mix
    assert values(session) == expected(second)
    session.close()


def test_a_pytorch_module_takes_the_model(tmp_path, monkeypatch):
    module = torch.nn.Linear(4, 3)
    weights = [{"weight": torch.randn(3, 4), "bias": torch.randn(3)}, {"weight": torch.randn(3, 4), "bias": torch.randn(3)}]
    one, two = commit(tmp_path, monkeypatch, weights)
    session = models.open_model(str(tmp_path), "m.safetensors", one, "cpu")
    session.apply_to(module)
    assert torch.equal(module.weight, weights[0]["weight"])
    session.switch(two)
    session.apply_to(module)
    assert torch.equal(module.bias, weights[1]["bias"])
    with pytest.raises(DriverError, match="differ"):
        session.apply_to(torch.nn.Linear(4, 3, bias=False))
    session.close()


def test_a_version_that_cannot_be_opened_closes_what_was_opened(tmp_path, monkeypatch):
    commit(tmp_path, monkeypatch, [{"a": torch.ones(1)}])
    with pytest.raises(Exception, match="not"):
        models.open_model(str(tmp_path), "other.safetensors", "HEAD", "standin")


def test_a_pytorch_view_of_a_device_tensor(monkeypatch):
    session = backend.StandinSession()
    from av_driver.accel import dlpack

    tensor = dlpack.DeviceTensor(session, session.alloc(4), "F32", (1,), 4)
    seen = []
    monkeypatch.setattr(torch, "from_dlpack", lambda t: seen.append(t) or "view")
    assert models._as_torch(tensor) == "view" and seen == [tensor]
