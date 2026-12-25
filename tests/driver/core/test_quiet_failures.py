"""Things that fail without harm: counting a load, a stored archive list, an unchanged checkpoint, a listener's bad request."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from av_driver.accel import control, saving
from av_driver.cache import ranged
from av_driver.core import metrics
from av_driver.errors import DriverError
from av_sdk import storage


def test_counting_a_load_never_breaks_it(driver_home, monkeypatch):
    def full(*args):
        raise OSError("disk full")

    monkeypatch.delenv("AV_DRIVER_METRICS", raising=False)
    monkeypatch.setattr(metrics, "atomic_write_json", full)
    metrics.record_gpu(1, 0.1)


def test_a_stored_archive_list_that_is_missing_is_not_an_error():
    def gone(*args):
        raise DriverError("not_found", "no list")

    blocks = SimpleNamespace(service=SimpleNamespace(get=gone))
    assert ranged.RangedReader.stored_index(blocks, "a" * 64, 1, "b" * 64, "archive") is None


def test_an_unknown_request_to_a_shared_model_is_answered():
    owner = object.__new__(control.Controller)
    assert owner._answer({"do": "nothing"}) == {"error": ("validation", "unknown request")}

    def refuse():
        raise DriverError("validation", "in use")

    owner.session = SimpleNamespace(release=refuse)
    assert owner._answer({"do": "release"})["error"][0] == "validation"


def test_saving_the_same_values_again_gives_the_commit_that_holds_them(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "open_repository", lambda root: SimpleNamespace(branches=lambda: {"b": "c" * 64}))

    def same(*args, **kwargs):
        raise storage.StorageError("validation", "nothing", "nothing_to_commit")

    monkeypatch.setattr(storage, "commit_changes", same)
    commit = saving.repository_commit(str(tmp_path), "model", "b")
    assert commit(tmp_path / "w", "m") == "c" * 64

    def broken(*args, **kwargs):
        raise storage.StorageError("validation", "no", "other")

    monkeypatch.setattr(storage, "commit_changes", broken)
    with pytest.raises(storage.StorageError):
        commit(tmp_path / "w", "m")
