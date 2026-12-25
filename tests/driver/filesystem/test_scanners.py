"""Previews and scans do not set off fetching ahead on large files, and `status` names who holds files open."""
from __future__ import annotations

import os

from av_driver.fs import programs
from av_driver.fs.host import MountHost


class Seen(MountHost):
    """Only the parts `_fetches_ahead` and `opened_by` use."""

    def __init__(self):
        import threading

        self.openers, self._scanners, self._reader = {}, set(), threading.local()
        self.readahead = object()


class Entry:
    def __init__(self, size):
        self.size = size


def test_this_process_has_a_name_and_is_no_scanner():
    assert programs.executable(os.getpid()) and str(os.getpid()) in programs.name_of(os.getpid())
    assert not programs.is_scanner(os.getpid())
    assert programs.name_of(2**31 - 7) == f"pid {2**31 - 7}" and programs.executable(2**31 - 7) == ""


def test_a_scanner_fetches_ahead_only_on_small_files(monkeypatch):
    monkeypatch.setattr(programs, "executable", lambda pid: "MsMpEng.exe" if pid == 7 else "python.exe")
    host = Seen()
    host.opened_by(1, 7)
    host.opened_by(2, 8)
    big, small = Entry(programs.PREVIEW_LIMIT + 1), Entry(10)
    host.note_reader(1)
    assert not host._fetches_ahead(big) and host._fetches_ahead(small)
    host.note_reader(2)
    assert host._fetches_ahead(big)
    host.readahead = None
    assert not host._fetches_ahead(small)
