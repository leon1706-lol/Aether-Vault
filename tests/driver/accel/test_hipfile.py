"""AMD direct storage access against a compiled stand-in with the real ABI."""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

from av_driver.accel import direct, hipfile, loader
from av_driver.errors import DriverError
from tests.driver.accel.test_pipeline import model_file

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux") or shutil.which("gcc") is None,
                                reason="builds a small shared library; hipFile is Linux only")


@pytest.fixture(scope="module")
def stub(tmp_path_factory):
    out = tmp_path_factory.mktemp("hipfile") / "libhipfile_stub.so"
    subprocess.run(["gcc", "-shared", "-fPIC", "-D_FILE_OFFSET_BITS=64", "-o", str(out),
                    str(Path(__file__).with_name("hipfile_stub.c"))], check=True, timeout=120)
    return str(out)


class Tensor:
    def __init__(self, size):
        self.memory = ctypes.create_string_buffer(max(1, size))
        self.size = size

    def data_ptr(self):
        return ctypes.addressof(self.memory)

    def bytes(self):
        return self.memory.raw[: self.size]


@pytest.fixture
def amd(stub, monkeypatch):
    """A ROCm build of PyTorch, as far as `direct` looks."""
    made = []

    def empty(shape, dtype, device):
        count = 1
        for each in shape:
            count *= each
        tensor = Tensor(count * (8 if dtype == "i64" else 4))
        made.append(device)
        return tensor

    torch = types.SimpleNamespace(float32="f32", int64="i64", empty=empty, version=types.SimpleNamespace(hip="6.0"))
    monkeypatch.setattr(loader, "_torch", lambda: torch)
    real = hipfile.load_library
    monkeypatch.setattr(hipfile, "load_library", lambda names=(stub,): real((stub,)))
    monkeypatch.delenv("STUB_HIPFILE", raising=False)
    return made


def test_each_tensor_is_read_from_its_place_despite_short_reads(tmp_path, amd):
    expected = model_file(tmp_path / "m.safetensors", {"a": ("F32", [40]), "b": ("I64", [3]), "none": ("F32", [0])})
    assert direct.available() == ""
    got = direct.load(tmp_path / "m.safetensors", "hip:1")
    assert {name: t.bytes() for name, t in got.items()} == expected and set(amd) == {"cuda:1"}


@pytest.mark.parametrize("behaviour", ["refuse", "error"])
def test_a_library_that_cannot_read_falls_back_to_the_normal_way(tmp_path, amd, monkeypatch, behaviour):
    model_file(tmp_path / "m.safetensors", {"a": ("F32", [4])})
    monkeypatch.setenv("STUB_HIPFILE", behaviour)
    monkeypatch.setattr(loader, "load_safetensors", lambda path, device, names: {"normal": device})
    with pytest.warns(UserWarning, match="normal way"):
        assert direct.load(tmp_path / "m.safetensors", "cuda:0") == {"normal": "cuda:0"}


def test_a_file_shorter_than_asked_is_an_integrity_failure(tmp_path, stub):
    (tmp_path / "short").write_bytes(b"abc")
    memory = ctypes.create_string_buffer(8)
    with hipfile.HipFile(tmp_path / "short", hipfile.load_library((stub,))) as source:
        with pytest.raises(DriverError, match="shorter"):
            source.read(ctypes.addressof(memory), 8, 0)


def test_without_the_library_the_reason_is_said(amd, monkeypatch):
    monkeypatch.setattr(hipfile, "load_library", lambda names=(): None)
    assert "libhipfile" in direct.available()
    assert os.path.basename(hipfile.LIBRARIES[-1]) == "libhipfile.so"
