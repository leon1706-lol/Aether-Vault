"""A neighbour that asks for nonsense or for a repository that is gone, and the benchmark's entry."""
from __future__ import annotations

import pytest

from av_driver.bench import run as bench
from av_driver.errors import DriverError
from av_driver.peer import server
from av_sdk import storage


def test_a_digest_that_is_not_one_and_a_repository_that_is_gone(monkeypatch):
    with pytest.raises(DriverError, match="not a digest"):
        server._digest_text("../x")

    def gone(root):
        raise storage.StorageError("not_a_repo", "gone", "not_a_repo")

    monkeypatch.setattr(storage, "open_repository", gone)
    service = object.__new__(server.Service)
    service._holds, service._clock = {}, lambda: 0.0
    assert service._in_project("nowhere", "a" * 64) is False


def test_the_benchmark_measures_in_a_scratch_folder(monkeypatch):
    seen = []
    monkeypatch.setattr(bench.api, "filesystem_drivers", lambda: {"dokan": False})
    monkeypatch.setattr(bench, "measure", lambda base, size, runs, mounts, say: seen.append((runs, mounts)) or {"ok": 1})
    assert bench.benchmark(quick=True) == {"ok": 1} and bench.benchmark(runs=2) == {"ok": 1}
    assert seen == [(3, False), (2, False)]
