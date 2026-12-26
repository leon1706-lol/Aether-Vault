"""`AV_DRIVER_GPU`, `AV_DRIVER_ADAPTER` and `AV_DRIVER_LOG`."""
from __future__ import annotations

import logging

import pytest

from av_driver.accel import loader
from av_driver.core import runtime
from av_driver.fs import adapters


@pytest.mark.parametrize("value,device,kind", [
    ("", "cuda:1", "cuda"), ("auto", "hip:0", "hip"), ("off", "cuda:0", "cpu"), ("hip", "cuda:0", "hip"),
    ("CUDA", "hip:2", "cuda"), ("off", "standin", "standin"), ("nonsense", "cuda:0", "cuda"),
])
def test_the_graphics_backend_can_be_chosen_or_switched_off(monkeypatch, value, device, kind):
    monkeypatch.setenv("AV_DRIVER_GPU", value)
    assert loader._named(device)[0] == kind
    if kind == "cpu":
        assert loader.session_for(device) is None


def test_the_adapter_can_be_asked_for_from_the_environment(monkeypatch):
    asked = adapters.default_adapter("no-such-adapter")
    monkeypatch.setenv("AV_DRIVER_ADAPTER", "no-such-adapter")
    assert adapters.default_adapter() is asked is None
    monkeypatch.setenv("AV_DRIVER_ADAPTER", "auto")
    automatic = adapters.default_adapter()
    monkeypatch.delenv("AV_DRIVER_ADAPTER")
    assert type(automatic) is type(adapters.default_adapter())


@pytest.mark.parametrize("value,level", [("", logging.WARNING), ("debug", logging.DEBUG), ("loud", logging.WARNING)])
def test_the_runtime_log_level(monkeypatch, value, level):
    seen = {}
    monkeypatch.setenv("AV_DRIVER_LOG", value)
    monkeypatch.setattr(runtime.logging, "basicConfig", lambda **kwargs: seen.update(kwargs))
    monkeypatch.setattr(runtime.Runtime, "__init__", lambda self: None)
    monkeypatch.setattr(runtime.Runtime, "run", lambda self: 0)
    assert runtime.main() == 0 and seen["level"] == level
