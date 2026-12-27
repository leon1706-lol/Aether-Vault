"""Threat: two mounts or unmounts at the same moment leave a broken state."""
from __future__ import annotations

import threading

import pytest

from av_driver.errors import DriverError
from av_driver.fs import manager as manager_mod
from av_driver.fs.manager import MountManager
from tests.driver.filesystem.test_manager import FakeAdapter, home, repo, spec  # noqa: F401


def together(count, work):
    start, results = threading.Barrier(count), []

    def one(number):
        start.wait(10)
        try:
            results.append(("ok", work(number)))
        except DriverError as error:
            results.append(("refused", error.reason))

    threads = [threading.Thread(target=one, args=(n,)) for n in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    return results


def test_one_folder_is_mounted_once_and_unmounted_once(home, repo):  # noqa: F811
    manager = MountManager(FakeAdapter(), wait=5)
    made = together(4, lambda number: manager.mount({**spec(home, repo), "name": f"m{number}"}))
    assert [kind for kind, _ in made].count("ok") == 1 and manager.count() == 1
    assert len(manager_mod.read_records()) == 1
    ident = next(value["id"] for kind, value in made if kind == "ok")
    gone = together(4, lambda _: manager.unmount(ident))
    assert sorted(kind for kind, _ in gone) == ["ok", "refused", "refused", "refused"]  # nobody crashed on the way
    assert [kind for kind, _ in gone].count("ok") == 1 and manager.count() == 0 and manager_mod.read_records() == []


def test_a_second_unmount_while_the_first_is_under_way_is_turned_away(home, repo):  # noqa: F811
    """The same race, made certain: the first caller is held inside the adapter."""
    holding, release = threading.Event(), threading.Event()

    class Slow(FakeAdapter):
        def unmount(self, path):
            holding.set()
            release.wait(20)
            super().unmount(path)

    manager = MountManager(Slow(), wait=5)
    record = manager.mount({**spec(home, repo), "name": "one"})
    first = threading.Thread(target=manager.unmount, args=(record["id"],))
    first.start()
    try:
        assert holding.wait(20)
        with pytest.raises(DriverError, match="unmounted already"):
            manager.unmount("one")
    finally:
        release.set()
        first.join(30)
    assert manager.count() == 0
