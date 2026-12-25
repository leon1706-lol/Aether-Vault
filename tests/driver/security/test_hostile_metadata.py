"""Threat: a registry sends commit metadata that does not add up."""
from __future__ import annotations

import pytest

from av_sdk import storage

H = "a" * 64


@pytest.mark.parametrize("entry", [
    "not an object",
    {"size": 4},
    {"hash": H, "size": -1},
    {"hash": H, "size": True},
    {"hash": H, "size": 4, "layers": [{"hash": H, "size": 4}], "chunks": [{"hash": H, "size": 4, "offset": 0}]},
    {"hash": H, "size": 4, "layers": [{"hash": H, "size": 9}]},
    {"hash": H, "size": 8, "chunks": [{"hash": H, "size": 4, "offset": 0}, {"hash": H, "size": 4, "offset": 2}]},
    {"hash": H, "size": 8, "chunks": [{"hash": H, "size": 4, "offset": 0}]},
])
def test_an_entry_that_is_wrong_is_refused(entry):
    with pytest.raises(storage.StorageError) as caught:
        storage.snapshot_from_commit({"hash": "c" * 64, "timestamp": 0, "tree": {"f": entry}}, "main")
    assert caught.value.code == "integrity_failed"


@pytest.mark.parametrize("commit", [{}, {"tree": []}, {"tree": {"code": {}}}])
def test_a_commit_without_a_usable_tree_is_refused(commit):
    with pytest.raises(storage.StorageError):
        storage.snapshot_from_commit({"hash": "c" * 64, **commit}, "main")
