"""The cleanup of what a stopped process left takes only that, and never stops its caller."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from av_driver import api
from av_driver.cache import area
from av_driver.cache.store import Cache


def stored(cache: Cache, tmp_path: Path, content: bytes) -> str:
    (tmp_path / "src").write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    cache.adopt(tmp_path / "src", digest, "me")
    return digest


def leftover(cache: Cache, name: str, folder: str = "ab") -> Path:
    path = cache.root / "objects" / folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"left")
    return path


def test_only_what_nothing_needs_is_removed(tmp_path):
    cache = Cache(tmp_path / "cache", budget_bytes=1 << 20)
    kept = cache.path_of(stored(cache, tmp_path, b"wanted" * 50))
    running = leftover(cache, f"{'c' * 62}.tmp.{os.getpid()}.1")
    gone = leftover(cache, f"{'d' * 62}.tmp.999999.1")
    unnamed = leftover(cache, f"{'e' * 62}.in.x.1")
    fresh = leftover(cache, "f" * 62)
    assert sorted(cache.sweep(lambda pid: pid == os.getpid())) == sorted([gone.name, unnamed.name])
    assert kept.is_file() and running.is_file() and fresh.is_file()
    assert cache.sweep(lambda pid: False, min_age=0) and not running.exists() and not fresh.exists() and kept.is_file()
    cache.close()


def test_a_file_that_is_busy_or_gone_meanwhile_is_passed_over(tmp_path, monkeypatch):
    cache = Cache(tmp_path / "cache", budget_bytes=1 << 20)
    busy, gone = leftover(cache, "b" * 62), leftover(cache, "a" * 62)
    real_stat, real_unlink = Path.stat, Path.unlink

    def stat(path, **options):
        if path.name == gone.name:
            raise FileNotFoundError(path)
        return real_stat(path, **options)

    def unlink(path, missing_ok=False):
        if path.name == busy.name:
            raise PermissionError(path)
        real_unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "stat", stat)
    monkeypatch.setattr(Path, "unlink", unlink)
    assert cache.sweep(lambda pid: False, min_age=0) == []
    cache.close()


def test_the_shared_cache_is_swept_and_a_broken_one_stops_nothing(driver_home, monkeypatch):
    assert area.sweep_store(lambda pid: False) == []  # no cache yet
    cache = Cache(driver_home / "cache", budget_bytes=1 << 20)
    stray = leftover(cache, f"{'a' * 62}.tmp.999999.1")
    cache.close()
    assert area.sweep_store(lambda pid: False) == [stray.name]

    def broken(self, alive, min_age=0):
        raise OSError("disk gone")

    monkeypatch.setattr(Cache, "sweep", broken)
    assert area.sweep_store(lambda pid: False) == []


def test_the_doctor_removes_what_a_stopped_process_left(driver_home):
    api.enable()
    cache = Cache(driver_home / "cache", budget_bytes=1 << 20)
    stray = leftover(cache, f"{'b' * 62}.tmp.999999.1")
    cache.close()
    fixed = api.doctor(fix=True)["fixed"]
    assert any("stopped process" in line for line in fixed) and not stray.exists()
