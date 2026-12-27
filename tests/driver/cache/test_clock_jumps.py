"""A computer's clock can jump: after sleep, a time-server correction or a user's change. Rights must only ever end early."""
from __future__ import annotations

import hashlib

import pytest

from av_driver.cache.store import GRANT_SECONDS, Cache


@pytest.mark.parametrize("jump", [GRANT_SECONDS + 1, 10 * GRANT_SECONDS])
def test_a_clock_that_jumps_forward_ends_the_right_but_keeps_the_bytes(tmp_path, jump):
    now = [1_000_000.0]
    cache = Cache(tmp_path / "cache", budget_bytes=1 << 20, clock=lambda: now[0])
    try:
        source = tmp_path / "piece"
        source.write_bytes(b"weights")
        digest = hashlib.sha256(b"weights").hexdigest()
        cache.adopt_local(source, digest, "alice")
        now[0] += jump
        assert not cache.may_read("alice", digest) and cache.open("alice", digest) is None
        cache.grant(digest=digest, scope="alice")  # proven again with the registry: the same bytes are served
        with cache.open("alice", digest) as lease:
            assert lease.path.read_bytes() == b"weights"
    finally:
        cache.close()


def test_a_clock_that_jumps_back_gives_nobody_else_a_right(tmp_path):
    now = [1_000_000.0]
    cache = Cache(tmp_path / "cache", budget_bytes=1 << 20, clock=lambda: now[0])
    try:
        source = tmp_path / "piece"
        source.write_bytes(b"weights")
        digest = hashlib.sha256(b"weights").hexdigest()
        cache.adopt_local(source, digest, "alice")
        now[0] -= 30 * GRANT_SECONDS
        assert cache.may_read("alice", digest) and not cache.may_read("bob", digest)
        cache.revoke("alice")  # a logout ends it whatever the clock says
        assert not cache.may_read("alice", digest)
    finally:
        cache.close()
