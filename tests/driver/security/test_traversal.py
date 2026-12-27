"""Threat: a commit names a file outside its folder (`..`, an absolute path, `.av`)."""
from __future__ import annotations

import pytest

from av_sdk import storage

GOOD = {"hash": "a" * 64, "size": 1, "type": "blob"}


@pytest.mark.parametrize("path", ["../evil", "a/../../evil", "/etc/passwd", "C:/windows/x", ".av/config", ".AV/config", ""])
def test_a_commit_with_an_unsafe_path_is_refused_whole(path):
    commit = {"hash": "c" * 64, "timestamp": 0, "parents": [], "tree": {"ok.txt": GOOD, path: GOOD}}
    with pytest.raises(storage.StorageError) as caught:
        storage.snapshot_from_commit(commit, "main")
    assert caught.value.reason == "unsafe_path"
