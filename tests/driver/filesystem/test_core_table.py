"""The compiled handle table and unmount rules answer as the Python rules do."""
from __future__ import annotations

import itertools

import pytest

from av_driver.fs import nativehost
from av_driver.fs.tree import ROOT
from av_driver.rules import mountstate
from av_sdk.storage import FileEntry, Snapshot

core = pytest.importorskip("av_driver._core", reason="the compiled core was not built here")

STATES = (mountstate.ACTIVE, mountstate.DRAINING, mountstate.UNMOUNTED)


def test_the_compiled_unmount_rules_are_the_python_ones():
    for state in STATES:
        assert core.may_start_read(state) == mountstate.may_start_read(state)
        for dirty, discard in itertools.product((False, True), repeat=2):
            assert core.begin_unmount(state, dirty, discard) == mountstate.begin_unmount(state, dirty, discard)
        for running, passed in itertools.product((0, 3), (False, True)):
            assert core.finish_unmount(state, running, passed) == mountstate.finish_unmount(state, running, passed)


def test_the_compiled_table_counts_what_is_held_open():
    table = core.HostTable()
    first, second, third = table.open(7, 30), table.open(8), table.open(9, 30)
    assert first and len({first, second, third}) == 3 and table.ino(second) == 8
    assert table.open_count() == 3 and table.pids() == [30]
    table.set_pid(second, 20)
    assert table.pid(second) == 20 and table.pids() == [20, 30]
    table.quiesce(second)  # closed by the program: still usable, no longer counted
    assert table.open_count() == 2 and table.pids() == [30] and table.ino(second) == 8
    for handle in (first, second, third):
        table.release(handle)
    for act in (table.quiesce, table.release):
        act(first)  # a handle that is gone is ignored
    table.set_pid(first, 1)
    assert table.ino(first) is None and table.pid(first) == 0 and table.open_count() == 0


def test_a_draining_mount_takes_no_new_reads():
    table = core.HostTable()
    table.state = mountstate.DRAINING
    assert table.state == mountstate.DRAINING and table.open(7) == 0


def test_changed_names_mark_their_folder_and_the_one_above():
    table = core.HostTable()
    assert not table.forgotten()
    table.changed("a/b/c")
    assert table.name_changed("a/b/c") and not table.name_changed("a/b")
    assert table.folder_changed("a/b") and table.folder_changed("a") and not table.folder_changed("")
    table.changed("top")
    assert table.folder_changed("")
    table.forget()
    assert table.forgotten()


def version(name: str) -> Snapshot:
    return Snapshot("c" * 64, "main", 0.0, {name: FileEntry(name, 0, "a" * 64, "file", "whole", ())})


def test_no_index_is_built_where_the_format_or_the_chosen_core_cannot(monkeypatch):
    monkeypatch.delenv("AV_DRIVER_CORE", raising=False)
    assert nativehost.index_tree(version("plain")) is not None
    assert nativehost.index_tree(version("n" * 70_000)) is None  # a name longer than the format holds
    monkeypatch.setenv("AV_DRIVER_CORE", "python")
    assert nativehost.index_tree(version("plain")) is None


def test_the_compiled_host_stops_counting_a_file_its_program_closed(monkeypatch):
    monkeypatch.delenv("AV_DRIVER_CORE", raising=False)
    host = nativehost.plain_host(version("plain"), None, None, None, True)
    handle = host.open(host.lookup(ROOT, "plain"))
    assert host.open_count() == 1
    host.quiesce(handle)
    assert host.open_count() == 0
    host.release(handle)
