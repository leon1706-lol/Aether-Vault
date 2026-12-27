"""Keeping a copy of tensors before saving, and the files programs use to find a shared model."""
from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from av_driver.accel import dlpack, loader, saving, sharing
from av_driver.errors import DriverError


class Tensor:
    def __init__(self, cuda, how="copy"):
        self.is_cuda, self.how, self.dtype, self.shape = cuda, how, "F32", (2,)

    def numel(self):
        return 2

    def element_size(self):
        return 4

    def detach(self):
        return SimpleNamespace(clone=lambda: "cloned")


@pytest.mark.parametrize("free,want", [(1 << 40, "cloned"), (0, "pinned")])
def test_a_held_copy_stays_on_the_card_only_while_it_fits(monkeypatch, free, want):
    made = SimpleNamespace(copy_=lambda source: "pinned")
    torch = SimpleNamespace(cuda=SimpleNamespace(mem_get_info=lambda: (free, free)), empty=lambda *a, **k: made)
    monkeypatch.setattr(loader, "_torch", lambda: torch)
    device = dlpack.DeviceTensor.__new__(dlpack.DeviceTensor)
    monkeypatch.setattr(dlpack.DeviceTensor, "dtype", "U8", raising=False)
    monkeypatch.setattr(dlpack.DeviceTensor, "shape", (1,), raising=False)
    monkeypatch.setattr(dlpack.DeviceTensor, "tobytes", lambda self: b"x", raising=False)
    held = saving.hold({"d": device, "host": Tensor(False), "card": Tensor(True)})
    assert held == {"d": ("U8", (1,), b"x"), "host": "cloned", "card": want}


def test_a_model_of_a_snapshot_needs_a_path_and_a_reader():
    from av_sdk import storage

    with pytest.raises(DriverError, match="needs the path"):
        loader.open_model(storage.Snapshot("0" * 64, "", 0.0, {}))


def test_the_secret_written_by_another_program_first_is_used(monkeypatch):
    real = os.open

    def raced(path, flags, mode=0o777):
        if str(path).endswith("share-secret"):
            with open(path, "wb") as out:
                out.write(b"theirs")
            raise FileExistsError
        return real(path, flags, mode)

    monkeypatch.setattr(os, "open", raced)
    assert sharing.secret() == b"theirs"


def test_a_share_folder_that_belongs_to_someone_else_is_refused(monkeypatch):
    monkeypatch.setattr(os, "getuid", lambda: 1000, raising=False)
    monkeypatch.setattr(os, "lstat", lambda path: SimpleNamespace(st_mode=0o040777, st_uid=0))
    with pytest.raises(DriverError, match="someone else"):
        sharing._short_folder()
