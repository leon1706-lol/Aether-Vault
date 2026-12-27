"""Every module has one interface; the optional ones can really be off."""
import pytest

from av_driver import api, driver_version
from av_driver.core import health, modules
from av_driver.core import runtime as runtime_mod
from av_driver.errors import DriverError


def test_every_module_has_the_whole_interface():
    for module in modules.MODULES.values():
        assert module.version == driver_version() and module.capabilities and set(module.requires) <= set(modules.MODULES)
        part = module.start()
        assert (part is not None) == bool(module.service)
        module.stop(part)
    listed = {m["name"]: m for m in api.modules()}
    assert listed["fs"]["capabilities"] == ["mount", "overlay"] and listed["fs"]["version"] == driver_version()


@pytest.mark.parametrize("spec, needed", [({}, ["fs"]), ({"mode": "writeback"}, ["fs", "writeback"]),
                                          ({"source": "folder"}, ["fs", "lake"]), ({"adapter": "kernel"}, ["fs", "kernel"])])
def test_a_mount_needs_the_modules_it_uses(spec, needed):
    assert runtime_mod.mount_modules(spec) == needed
    with pytest.raises(DriverError, match=f"av driver enable {needed[-1]}"):
        modules.require(needed, needed[:-1])
    modules.require(needed, needed)


def test_the_new_modules_are_off_until_asked_for():
    assert not {"writeback", "lake", "kernel"} & set(modules.DEFAULT_ENABLED)
    assert modules.closure(["writeback"])[-1] == "writeback" and "fs" in modules.closure(["lake"])


def test_each_health_check_answers_with_sentences(monkeypatch):
    for module in modules.MODULES.values():
        assert all(isinstance(problem, str) and problem for problem in module.health())
    monkeypatch.setattr(api, "filesystem_drivers", lambda: {"fuse3": False})
    assert "install --filesystem" in health.filesystem()[0]
    monkeypatch.setattr(api, "filesystem_drivers", lambda: {"fuse3": True})
    assert health.filesystem() == []
    monkeypatch.setattr(api, "open_cache", lambda: (_ for _ in ()).throw(OSError("broken")))
    assert "cannot be opened" in health.cache()[0]
    monkeypatch.setattr(health.shutil, "which", lambda _name: None)
    assert health.containers()
    monkeypatch.setattr("av_driver.kernel.status", lambda: {"loaded": False})
    assert health.kernel()
    monkeypatch.setattr("av_driver.accel.probe.cards", lambda: {"cuda": {"available": False}})
    assert health.graphics()
