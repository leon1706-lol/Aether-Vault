"""`ui.can_ask`: a person can answer only at a real terminal."""
from __future__ import annotations

import os
import sys

import pytest

from av_cli import ui


class Stdin:
    def __init__(self, tty, descriptor=None):
        self.tty, self.descriptor = tty, descriptor

    def isatty(self):
        return self.tty

    def fileno(self):
        if self.descriptor is None:
            raise OSError("no descriptor")
        return self.descriptor


def test_no_terminal_no_question(monkeypatch):
    monkeypatch.setattr(sys, "stdin", Stdin(False))
    assert ui.can_ask() is False


def test_a_stand_in_that_says_terminal_is_believed(monkeypatch):
    monkeypatch.setattr(sys, "stdin", Stdin(True))
    assert ui.can_ask() is True


@pytest.mark.skipif(os.name != "nt", reason="only Windows calls the empty device a terminal")
def test_windows_empty_device_is_nobody(monkeypatch):
    with open(os.devnull) as empty:
        monkeypatch.setattr(sys, "stdin", Stdin(True, empty.fileno()))
        assert ui.can_ask() is False
