"""Finding macFUSE or FUSE-T and unmounting, checked on every platform with stand-ins. Live mounts on macOS are the
conformance suite's job (CI job `driver-macos`)."""
from __future__ import annotations

import sys
import types

import pytest

from av_driver.errors import DriverError
from av_driver.fs import adapters
from av_driver.fs.adapters.macos import MacFuseAdapter


def test_available_needs_the_binding_and_a_library(tmp_path, monkeypatch):
    import importlib.util

    library = tmp_path / "libfuse-t.dylib"
    monkeypatch.delenv("FUSE_LIBRARY_PATH", raising=False)
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object())
    assert not MacFuseAdapter().available((str(library),))
    library.write_bytes(b"")
    assert MacFuseAdapter().available((str(library),))
    monkeypatch.setenv("FUSE_LIBRARY_PATH", str(tmp_path / "none"))
    assert not MacFuseAdapter().available((str(library),))
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    assert not MacFuseAdapter().available((str(library),))


def test_unmount_forces_only_when_asking_nicely_fails():
    calls: list[list[str]] = []

    def run(codes):
        def call(command, **_):
            calls.append(command)
            return types.SimpleNamespace(returncode=codes.pop(0))
        return call

    MacFuseAdapter().unmount("/m", run([0]))
    assert calls == [["umount", "/m"]]
    MacFuseAdapter().unmount("/m", run([1, 0]))
    assert calls[-1][:3] == ["diskutil", "unmount", "force"]
    with pytest.raises(DriverError):
        MacFuseAdapter().unmount("/m", run([1, 1]))


def test_macos_gets_its_own_adapter(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(MacFuseAdapter, "available", lambda self: True)
    assert isinstance(adapters.default_adapter(), MacFuseAdapter)
    assert adapters.default_adapter("dokany") is None
