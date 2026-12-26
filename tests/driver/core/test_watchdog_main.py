"""The watchdog's own entry, run inside the test so that it is measured: what it ends and what it starts afterwards."""
from __future__ import annotations

import os
import subprocess

import pytest

from av_driver.core import watchdog


@pytest.mark.parametrize("still_there,word", [(True, "hung"), (False, "died")])
def test_a_runtime_that_is_gone_or_hung_is_ended_and_cleaned_up_after(monkeypatch, still_there, word):
    ran, killed = [], []

    def kill(pid, signal):
        killed.append(pid)
        raise OSError("already gone")

    monkeypatch.setattr(watchdog, "watch", lambda pid, beat: "release")
    monkeypatch.setattr(watchdog, "alive", lambda pid: still_there)
    monkeypatch.setattr(os, "kill", kill)
    monkeypatch.setattr(subprocess, "call", lambda command: ran.append(command) or 7)
    assert watchdog.main(["watchdog", "4242", "beat", "python"]) == 7
    assert killed == ([4242] if still_there else [])
    assert ran == [["python", "-m", "av_driver.core.aftercrash", word]]


def test_nothing_is_done_when_the_last_mount_is_gone(monkeypatch):
    monkeypatch.setattr(watchdog, "watch", lambda pid, beat: "end")
    assert watchdog.main(["watchdog", "4242", "beat", "python"]) == 0


def test_a_process_of_another_user_counts_as_alive(monkeypatch):
    def refused(pid, signal):
        raise PermissionError

    monkeypatch.setattr(watchdog.sys, "platform", "linux")
    monkeypatch.setattr(os, "kill", refused)
    assert watchdog.alive(1)
