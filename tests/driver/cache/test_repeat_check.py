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
