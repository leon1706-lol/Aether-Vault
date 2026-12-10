"""V1.9.0: boundary tests for the rate limiter (window edge, retry-after, prune edge, Redis TTL fallback) and the
rate-limit spec parser; they kill the mutants the first baseline run left alive (scripts/mutation_check.py)."""
from __future__ import annotations

import asyncio

import pytest

from av_server.rate_limit import (
    Limit,
    RedisWindowRateLimiter,
    WindowRateLimiter,
    bucket_class_for,
    parse_limit,
)


@pytest.mark.parametrize("spec,seconds", [("1/s", 1), ("1/sec", 1), ("1/second", 1), ("1/m", 60), ("1/min", 60), ("1/minute", 60),
                                          ("1/h", 3600), ("1/hour", 3600)])
def test_every_unit_alias_has_its_length(spec, seconds):
    assert parse_limit(spec) == Limit(1, seconds)


def test_parse_limit_edges():
    assert parse_limit("0/minute") is None and parse_limit("-3/minute") is None
    assert parse_limit(" 10 / Minute ") == Limit(10, 60)
    for off in (None, "", "  ", "off", "disabled", "none"):
        assert parse_limit(off) is None
    for bad in ("10", "x/minute", "10/day", "/minute"):
        with pytest.raises(ValueError):
            parse_limit(bad)


def test_bucket_classes():
    assert bucket_class_for("/api/admin/gc") == "gc" and bucket_class_for("/api/admin/gc/status") == "gc"
    assert bucket_class_for("/api/admin/gcx") == "default"
    assert bucket_class_for("/api/events") == "events" and bucket_class_for("/api/webhooks/1") == "events"
    assert bucket_class_for("/api/health") is None and bucket_class_for("/docs") is None and bucket_class_for("/x") is None
    assert bucket_class_for("/api/refs") == "default"


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_exactly_max_requests_pass_and_the_next_is_refused_with_the_remaining_window():
    clock = _Clock()
    limiter = WindowRateLimiter({"default": Limit(2, 10)}, now_fn=clock)
    assert limiter.check("c", "default") is None and limiter.check("c", "default") is None
    assert limiter.check("c", "default") == 10
    clock.t = 4.0
    assert limiter.check("c", "default") == 6
    clock.t = 4.2
    assert limiter.check("c", "default") == 6           # ceil(5.8)
    assert limiter.check("other", "default") is None    # another client has its own window
    assert limiter.check("c", "unlimited-class") is None


def test_the_window_rolls_over_exactly_at_its_length():
    clock = _Clock()
    limiter = WindowRateLimiter({"default": Limit(1, 10)}, now_fn=clock)
    assert limiter.check("c", "default") is None
    clock.t = 9.99
    assert limiter.check("c", "default") is not None
    clock.t = 10.0
    assert limiter.check("c", "default") is None


def test_expired_buckets_are_pruned_at_the_interval_edge_and_live_ones_kept():
    clock = _Clock()
    limiter = WindowRateLimiter({"default": Limit(5, 10)}, now_fn=clock)
    limiter.check("old", "default")
    clock.t = 299.9
    limiter.check("new", "default")                    # inside the prune interval: nothing is swept
    assert ("old", "default") in limiter._buckets
    clock.t = 300.0                                    # exactly one interval: swept; "old" expired long ago
    limiter.check("new2", "default")
    assert ("old", "default") not in limiter._buckets and ("new2", "default") in limiter._buckets
    clock.t = 600.0
    limiter.check("x", "default")
    clock.t = 600.0 + 9.99
    limiter._last_prune = 0.0
    limiter.check("y", "default")
    assert ("x", "default") in limiter._buckets        # a window not yet over survives the sweep
    clock.t = 610.0
    limiter._last_prune = 0.0
    limiter.check("z", "default")
    assert ("x", "default") not in limiter._buckets    # a window over by exactly its length goes


class _Redis:
    def __init__(self, counts, ttl):
        self.counts, self.ttl_value, self.calls = list(counts), ttl, 0

    async def eval(self, *_args):
        return self.counts.pop(0)

    async def ttl(self, _key):
        if isinstance(self.ttl_value, Exception):
            raise self.ttl_value
        return self.ttl_value


def _redis_check(counts, ttl, max_requests=2):
    limiter = RedisWindowRateLimiter(_Redis(counts, ttl), {"default": Limit(max_requests, 60)}, now_fn=lambda: 1000.0)
    return [asyncio.run(limiter.check("c", "default")) for _ in counts]


def test_redis_limiter_allows_up_to_the_limit_and_reports_the_key_ttl():
    assert _redis_check([1, 2, 3], 17) == [None, None, 17]


@pytest.mark.parametrize("ttl,expected", [(0, 60), (-1, 60), (-2, 60), (None, 60), (1, 1), (59, 59)])
def test_redis_retry_after_falls_back_to_the_window_when_the_ttl_is_unusable(ttl, expected):
    assert _redis_check([3], ttl) == [expected]


def test_redis_ttl_failure_and_eval_failure_fail_open_or_to_the_window():
    assert _redis_check([3], RuntimeError("down")) == [60]

    class _Dead(_Redis):
        async def eval(self, *_a):
            raise RuntimeError("down")

    limiter = RedisWindowRateLimiter(_Dead([], 1), {"default": Limit(1, 60)}, now_fn=lambda: 0.0)
    assert asyncio.run(limiter.check("c", "default")) is None
    assert asyncio.run(RedisWindowRateLimiter(_Redis([], 1), {}, now_fn=lambda: 0.0).check("c", "default")) is None


def test_limit_specs_are_immutable():
    import dataclasses

    with pytest.raises(dataclasses.FrozenInstanceError):
        Limit(1, 1).max_requests = 2
