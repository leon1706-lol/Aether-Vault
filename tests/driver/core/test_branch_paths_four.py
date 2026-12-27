"""Failure names of the Linux adapter and the group's memory of which commit holds what."""
from __future__ import annotations

import errno
from collections import OrderedDict
from types import SimpleNamespace

from av_driver.errors import DriverError
from av_driver.fabric import client, service
from av_driver.fs.adapters import linux


def test_a_missing_entry_is_reported_as_missing():
    assert linux.errno_of(SimpleNamespace(reason="not_found")) == errno.ENOENT
    assert linux.errno_of(DriverError("switched_off", "gone")) > 0
    assert linux.errno_of(RuntimeError("anything")) == errno.EIO


def test_the_commits_a_node_remembers_are_bounded(monkeypatch):
    monkeypatch.setattr(client, "authority", lambda state: SimpleNamespace(holds=lambda project, commit: [commit]))
    node = object.__new__(service.FabricService)
    node._holds = OrderedDict()
    for number in range(40):
        assert node._commit_holds({}, "p", f"c{number}") == {f"c{number}"}
    assert len(node._holds) == 32
    assert node._granted({"grant_key": ""}, "not a grant", "a") is False


def test_a_computer_in_no_group_answers_nothing(monkeypatch):
    monkeypatch.setattr(service.group, "load", lambda: None)
    node = object.__new__(service.FabricService)
    assert node.handle(None, {"op": "object"}) == service.server.MISSING
