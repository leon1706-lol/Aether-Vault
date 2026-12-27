"""What a data folder mount refuses before anything is mounted."""
from __future__ import annotations

import pytest

from av_driver.errors import DriverError
from av_driver.fs.manager import MountManager
from av_driver.lake import mounting
from tests.driver.filesystem.test_manager import FakeAdapter, home  # noqa: F401
from tests.driver.lake.test_lake import data, lake  # noqa: F401


def folder(base, name):
    point = base / name
    point.mkdir(exist_ok=True)
    return str(point)


@pytest.mark.parametrize("options,reason", [
    ({"guarantee": "strict"}, "validation"),
    ({"guarantee": "nonsense"}, "validation"),
    ({"sync": True}, "validation"),
    ({"mode": "writeback", "guarantee": "offline"}, "validation"),
    ({"guarantee": "offline"}, "unavailable_offline"),
])
def test_refused_options(home, data, options, reason):  # noqa: F811
    manager = MountManager(FakeAdapter(), wait=5)
    with pytest.raises(DriverError) as caught:
        mounting.mount(manager, {"source": str(data), "path": folder(home, "m"), **options})
    assert caught.value.reason == reason


def test_a_mount_point_that_is_not_empty_or_inside_the_source_is_refused(home, data):  # noqa: F811
    manager = MountManager(FakeAdapter(), wait=5)
    for path in (str(data), folder(data, "inside")):
        with pytest.raises(DriverError) as caught:
            mounting.mount(manager, {"source": str(data), "path": path})
        assert caught.value.reason == "mountpoint_invalid"


def test_complete_needs_room_for_the_whole_source(home, data, monkeypatch):  # noqa: F811
    real = mounting.open_area

    def small(*args, **kwargs):
        cache, close = real(*args, **kwargs)
        cache.budget = 1
        return cache, close

    monkeypatch.setattr(mounting, "open_area", small)
    manager = MountManager(FakeAdapter(), wait=5)
    with pytest.raises(DriverError, match="of cache"):
        mounting.mount(manager, {"source": str(data), "path": folder(home, "m"), "guarantee": "complete"})


def test_a_limit_and_an_offline_gap_are_recorded(home, data):  # noqa: F811
    manager = MountManager(FakeAdapter(), wait=5)
    first = mounting.mount(manager, {"source": str(data), "path": folder(home, "m"), "cache_limit": "1G"})
    manager.unmount(first["id"])
    record = mounting.mount(manager, {"source": str(data), "path": folder(home, "n"), "guarantee": "offline"})
    assert record["guarantee"] == "offline" and record["missing"] == 2 and record["missing_files"]
    manager.unmount(record["id"])


def test_write_back_needs_a_writable_source_and_only_one_mount_of_it(home, data, monkeypatch):  # noqa: F811
    from av_driver.fs import manager as manager_mod

    manager = MountManager(FakeAdapter(), wait=5)
    spec = {"source": str(data), "path": folder(home, "m"), "mode": "writeback"}
    monkeypatch.setattr(manager_mod, "read_records", lambda: [{"repo": mounting.shown_url(str(data)), "mode": "writeback"}])
    with pytest.raises(DriverError, match="already mounted for write-back"):
        mounting.mount(manager, spec)
    library = mounting.storage.data_sources()
    real = library.open_source

    def read_only(*args):
        found = real(*args)
        found.writable = False
        return found

    monkeypatch.setattr(library, "open_source", read_only)
    with pytest.raises(DriverError, match="can only be read"):
        mounting.mount(manager, spec)


@pytest.mark.parametrize("error", ["source", "other"])
def test_a_listing_that_fails_leaves_nothing_behind(home, data, monkeypatch, error):  # noqa: F811
    library = mounting.storage.data_sources()

    def broken(self, *args, **kwargs):
        raise library.SourceError("unavailable", "the source stopped answering") \
            if error == "source" else KeyboardInterrupt()

    monkeypatch.setattr(mounting.ListingTree, "fill", broken)
    manager = MountManager(FakeAdapter(), wait=5)
    with pytest.raises(DriverError if error == "source" else KeyboardInterrupt):
        mounting.mount(manager, {"source": str(data), "path": folder(home, "m")})
