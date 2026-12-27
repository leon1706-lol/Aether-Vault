"""Loading with conversion on the processor, a cancelled load, and the sources `open_model` takes."""
from __future__ import annotations

import hashlib

import types

import pytest

from av_driver.accel import loader
from av_driver.data.safetensors import open_tensors
from av_driver.errors import DriverError

np = pytest.importorskip("numpy")
save_file = pytest.importorskip("safetensors.numpy").save_file


@pytest.fixture
def model(tmp_path):
    save_file({"w": np.arange(6, dtype="float32")}, str(tmp_path / "m.safetensors"))
    return tmp_path / "m.safetensors"


def test_conversion_on_the_processor(model, monkeypatch):
    monkeypatch.setattr(loader, "_torch", lambda: None)
    dtype, shape, data = loader.load_safetensors(str(model), "cpu", dtype="F16")["w"]
    assert dtype == "F16" and shape == (6,) and np.frombuffer(data, "float16").tolist() == [0, 1, 2, 3, 4, 5]


def test_a_cancelled_load_frees_what_it_made(model):
    with pytest.raises(DriverError):
        loader.load_safetensors(str(model), "standin", dtype="F16", cancelled=lambda: True)
    loader.close_sessions()


def test_an_opened_file_is_a_source(model):
    from av_sdk import storage

    data = model.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    entry = storage.FileEntry("m.safetensors", len(data), digest, "artifact", "whole", (storage.Piece(digest, 0, len(data)),))
    opened = open_tensors(storage.Snapshot("0" * 64, "", 0.0, {entry.path: entry}), entry.path,
                          lambda digest, size, offset, length: data[offset:offset + length])
    assert list(loader.open_model(opened).tensors) == ["w"]


@pytest.mark.parametrize("build,kind,used", [({"cuda": "12.6"}, "cuda", True), ({"cuda": "12.6"}, "hip", False),
                                             ({"hip": "6.0", "cuda": None}, "hip", True), ({"hip": "6.0"}, "cuda", False),
                                             ({}, "cuda", False), ({"cuda": "12.6"}, "standin", False)])
def test_pytorch_is_used_only_for_the_make_of_card_it_was_built_for(monkeypatch, build, kind, used):
    torch = types.SimpleNamespace(version=types.SimpleNamespace(**build))
    monkeypatch.setattr(loader, "_torch", lambda: torch)
    assert (loader.torch_for(kind) is torch) is used

