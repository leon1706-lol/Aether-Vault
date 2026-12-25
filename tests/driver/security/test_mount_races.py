"""Threat: two mounts or unmounts at the same moment leave a broken state."""
from __future__ import annotations

import threading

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
    assert [kind for kind, _ in gone].count("ok") == 1 and manager.count() == 0 and manager_mod.read_records() == []
