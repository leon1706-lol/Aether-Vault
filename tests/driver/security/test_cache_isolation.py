"""Threat: one reader gets another reader's cached bytes, by knowing their digest."""
from __future__ import annotations

import hashlib

from av_driver.cache.store import Cache

DATA = b"only alice resolved a commit that holds this"
DIGEST = hashlib.sha256(DATA).hexdigest()


def test_knowing_a_digest_gives_nothing(tmp_path):
    cache = Cache(tmp_path / "cache", budget_bytes=1 << 20)
    try:
        source = tmp_path / "in"
        source.write_bytes(DATA)
        cache.adopt(source, DIGEST, "alice")
        assert cache.open("bob", DIGEST) is None and not cache.may_read("bob", DIGEST)
        lease = cache.open("alice", DIGEST)
        assert lease is not None and lease.path.read_bytes() == DATA
        lease.close()
        assert cache.usage("bob") == 0 and cache.usage("alice") == len(DATA)
    finally:
        cache.close()
