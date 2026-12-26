"""How often cached bytes are checked again: the settings that decide it, and the week a stamp is trusted."""
from __future__ import annotations

import hashlib
import os
import time

import pytest

from av_driver.cache import store
from av_driver.core import config


def digest_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.mark.parametrize("settings,level,by", [
    ({}, "session", "default"),
    ({"cache.verify": "always"}, "always", "cache.verify"),
    ({"cache.verify": "stamp"}, "session", "verify.limit"),  # the limit is stronger
    ({"verify.limit": "always"}, "always", "verify.limit"),
    ({"verify.limit": "stamp"}, "stamp", "verify.limit"),
    ({"verify.limit": "tuned"}, "stamp", "verify.limit"),
    ({"verify.limit": "tuned", "cache.verify": "always"}, "always", "cache.verify"),
    ({"verify.limit": "stamp", "cache.verify": "session"}, "session", "cache.verify"),
])
def test_the_level_in_force(settings, level, by):
    assert config.repeat_check({**config.default_config(), "settings": settings}) == (level, by)


def test_a_stamp_is_trusted_for_a_week(tmp_path, monkeypatch):
    path = tmp_path / "in"
    data = b"x" * 1000
    path.write_bytes(data)
    digest = digest_of(data)
    first = store.Cache(tmp_path / "cache", budget_bytes=10_000, verify="stamp")
    first.adopt(path, digest, "a")
    first.close()
    hashed: list[object] = []
    real = store._hash_file
    monkeypatch.setattr(store, "_hash_file", lambda p, *rest: hashed.append(p) or real(p, *rest))

    def read() -> int:
        cache = store.Cache(tmp_path / "cache", budget_bytes=10_000, verify="stamp")
        with cache.reading("a", digest) as held:
            assert held.read_bytes() == data
        cache.close()
        return len(hashed)

    assert read() == 0  # fresh: size and date are enough
    stored = tmp_path / "cache" / "objects" / digest[:2] / digest[2:]
    old = time.time() - store.STAMP_TRUSTED - 60
    os.utime(stored, (old, old))
    assert read() == 1  # the date changed, so the content is checked and the new date remembered
    assert read() == 1
    real_time = time.time
    monkeypatch.setattr(store.time, "time", lambda: real_time() + store.STAMP_TRUSTED + 60)
    assert read() == 2  # a week later it is checked again


def test_a_file_the_kernel_keeps_unchanged_is_not_hashed_again_after_a_restart(tmp_path, monkeypatch):
    """Where the file system has fs-verity. Linux itself is stood in for here, so that every system runs this."""
    import hashlib
    import sys

    from av_driver import kernel
    from av_driver.cache import store

    sealed: dict[str, bytes] = {}
    monkeypatch.setattr(store.sys, "platform", "linux")
    monkeypatch.setattr(kernel, "seal_file", lambda path: sealed.setdefault(path, hashlib.sha256(open(path, "rb").read()).digest()) and True)
    monkeypatch.setattr(kernel, "measure_file", lambda path: sealed.get(path))
    data = b"kept by the kernel"
    digest = hashlib.sha256(data).hexdigest()
    (tmp_path / "in").write_bytes(data)
    first = store.Cache(tmp_path / "cache", budget_bytes=1 << 20)
    path = first.adopt(tmp_path / "in", digest, "s")
    first.close()

    def hashed(*args):
        raise AssertionError("a sealed file was hashed again")

    real = store._hash_file
    for level in ("session", "stamp"):
        cache = store.Cache(tmp_path / "cache", budget_bytes=1 << 20, verify=level)
        monkeypatch.setattr(store, "_hash_file", hashed)
        cache.open("s", digest).close()
        monkeypatch.setattr(store, "_hash_file", real)
        cache.close()
    strict = store.Cache(tmp_path / "cache", budget_bytes=1 << 20, verify="always")
    monkeypatch.setattr(store, "_hash_file", hashed)
    with pytest.raises(AssertionError, match="hashed again"):  # the level that asks every time still does
        strict.open("s", digest)
    monkeypatch.setattr(store, "_hash_file", real)
    strict.close()
    sealed[str(path)] = b"another file now"  # replaced behind the cache's back
    path.write_bytes(b"x" * len(data))
    cache = store.Cache(tmp_path / "cache", budget_bytes=1 << 20)
    assert cache.open("s", digest) is None
    cache.close()
    assert sys.platform  # the real module was never replaced


def test_sealing_that_fails_changes_nothing(tmp_path, monkeypatch):
    import hashlib

    from av_driver import kernel
    from av_driver.cache import store

    def refused(path):
        raise OSError("read-only file system")

    monkeypatch.setattr(store.sys, "platform", "linux")
    monkeypatch.setattr(kernel, "seal_file", refused)
    data = b"plain"
    (tmp_path / "in").write_bytes(data)
    cache = store.Cache(tmp_path / "cache", budget_bytes=1 << 20)
    cache.adopt(tmp_path / "in", hashlib.sha256(data).hexdigest(), "s")
    assert cache._db.execute("select count(*) from sealed").fetchone()[0] == 0
    cache.close()


def test_measuring_a_file_that_is_not_sealed_says_so(tmp_path):
    from av_driver import kernel

    (tmp_path / "f").write_bytes(b"x")
    assert kernel.measure_file(str(tmp_path / "f")) is None  # no fs-verity here, or not a Linux at all
    assert kernel.measure_file(str(tmp_path / "absent")) is None
