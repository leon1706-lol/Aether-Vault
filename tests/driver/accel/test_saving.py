"""Saving from the card: the values of one moment, the same file the safetensors library writes, "saved" only once committed."""
from __future__ import annotations

import hashlib
import threading

import pytest

from av_driver.accel import backend, dlpack, saving
from av_driver.errors import DriverError
from av_sdk import storage
from tests.driver.accel.test_models import commit

torch = pytest.importorskip("torch")
st = pytest.importorskip("safetensors.torch")


def weights() -> dict:
    torch.manual_seed(3)
    return {"z.weight": torch.randn(4, 3), "a.weight": torch.randn(2), "count": torch.arange(5), "flag": torch.tensor([True]),
            "half": torch.randn(3, dtype=torch.float16), "bf": torch.randn(3, dtype=torch.bfloat16),
            "scalar": torch.tensor(2.5), "empty": torch.zeros(0, 4), "bytes": torch.arange(3, dtype=torch.uint8),
            "i32": torch.arange(3, dtype=torch.int32), "f64": torch.randn(2, dtype=torch.float64), "é": torch.ones(1)}


@pytest.mark.parametrize("metadata", [None, {"epoch": "3"}])
def test_the_file_is_the_librarys_own(tmp_path, metadata):
    saving.write_file(tmp_path / "ours.safetensors", saving.snapshot(weights()), metadata)
    st.save_file(weights(), tmp_path / "theirs.safetensors", metadata=metadata)
    assert (tmp_path / "ours.safetensors").read_bytes() == (tmp_path / "theirs.safetensors").read_bytes()


def test_device_tensors_are_copied_too_and_wrong_types_refused(tmp_path):
    session = backend.StandinSession()
    tensor = dlpack.DeviceTensor(session, session.alloc(8), "F32", (2,), 8)
    session.write(tensor.address, b"\0\0\x80?\0\0\0@")
    assert saving.snapshot({"t": tensor}) == {"t": ("F32", (2,), b"\0\0\x80?\0\0\0@")}
    with pytest.raises(DriverError, match="cannot hold"):
        saving.snapshot({"c": torch.zeros(1, dtype=torch.complex64)})
    with pytest.raises(DriverError, match="length"):
        saving.write_file(tmp_path / "x", {"t": ("F32", (3,), b"1234")})


def head(tmp_path, branch: str) -> dict:
    repository = storage.open_repository(tmp_path)
    return repository.resolve(repository.branches()[branch]).files


def test_saves_are_commits_and_training_goes_on_while_they_are_written(tmp_path, monkeypatch):
    commit(tmp_path, monkeypatch, [{"seed": torch.ones(1)}])
    saver = saving.Saver(str(tmp_path), "run/model.safetensors", "checkpoints")
    state = {"w": torch.ones(1000)}
    job = saver.save(state, "step 1")
    state["w"] += 41  # the program goes on; the checkpoint keeps the moment of the call
    first = job.wait(60)
    assert job.phase == "saved" and len(first) == 64 and saver.wait() == first
    entry = head(tmp_path, "checkpoints")["run/model.safetensors"]
    st.save_file({"w": torch.ones(1000)}, tmp_path / "expected")
    assert entry.hash == hashlib.sha256((tmp_path / "expected").read_bytes()).hexdigest()
    assert saver.save({"w": torch.ones(1000)}, "same").wait(60) == first  # nothing new: the same commit
    second = saver.save(state, "step 2").wait(60)
    assert second != first and storage.open_repository(tmp_path).resolve(second).parents == (first,)


def test_a_save_that_fails_says_so_and_never_saved(tmp_path, monkeypatch):
    def broken(written, message):
        raise DriverError("disk_full", "no room")

    saver = saving.Saver("unused", "m.safetensors", "b", commit=broken)
    job = saver.save({"w": torch.ones(2)}, "x")
    with pytest.raises(DriverError, match="no room"):
        job.wait(60)
    assert job.phase == "failed" and not job.commit
    assert saving.Saver("unused", "m", "b").wait() == ""


@pytest.mark.parametrize("on_busy", ["wait", "skip"])
def test_the_next_save_waits_or_is_skipped(on_busy):
    release = threading.Event()
    written = []

    def slow(path, message):
        release.wait(60)
        written.append(message)
        return "c" * 64

    saver = saving.Saver("unused", "m.safetensors", "b", on_busy=on_busy, commit=slow)
    first = saver.save({"w": torch.ones(1)}, "one")
    with pytest.raises(DriverError, match="still running"):
        first.wait(0.01)
    if on_busy == "skip":
        assert saver.save({"w": torch.ones(1)}, "two") is None
        release.set()
    else:
        threading.Timer(0.1, release.set).start()
        saver.save({"w": torch.ones(1)}, "two").wait(60)
    first.wait(60)
    assert written == (["one"] if on_busy == "skip" else ["one", "two"])


def test_refused_arguments_and_the_short_form(tmp_path, monkeypatch):
    for bad in ({"path": "../x", "branch": "b"}, {"path": "/x", "branch": "b"}, {"path": "x", "branch": "b", "on_busy": "later"}):
        with pytest.raises(DriverError):
            saving.Saver("unused", **bad)
    commit(tmp_path, monkeypatch, [{"seed": torch.ones(1)}])
    job = saving.save_safetensors({"w": torch.ones(3)}, str(tmp_path), "w.safetensors", "once")
    assert job.wait(60) == storage.open_repository(tmp_path).branches()["checkpoints"]


@pytest.mark.parametrize("room", [True, False], ids=["on-the-card", "pinned"])
def test_the_copy_of_card_tensors_is_private(monkeypatch, room):
    if not torch.cuda.is_available():
        pytest.skip("no NVIDIA card")
    state = {"w": torch.ones(1000, device="cuda"), "c": torch.ones(3)}
    if not room:
        monkeypatch.setattr(saving, "RESERVE", 1 << 60)
    held = saving.hold(state)
    assert held["w"].is_cuda is room and (room or held["w"].is_pinned())
    state["w"] += 1
    state["c"] += 1
    values = saving.snapshot(held)
    assert values["w"][2] == values["c"][2][:4] * 1000 and values["c"][2] == torch.ones(3).numpy().tobytes()
