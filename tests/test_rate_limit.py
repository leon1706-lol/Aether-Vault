"""Unit tests for the fixed-window rate limiter (python/av_server/rate_limit.py).

Pure-logic tests — no server, no database, no real time (injectable clock). The
TestClient-level integration (429 on GC, data-plane pass-through) lives in
tests/test_server.py behind the standard reachability skip.
"""

import pytest

from python.av_server.rate_limit import (
    Limit,
    WindowRateLimiter,
    bucket_class_for,
    build_limiter_from_env,
    parse_limit,
)


# ---------------------------------------------------------------------------
# parse_limit
# ---------------------------------------------------------------------------

def test_parse_limit_valid_specs():
    assert parse_limit("10/minute") == Limit(10, 60)
    assert parse_limit("5/S") == Limit(5, 1)
    assert parse_limit(" 200/HOUR ") == Limit(200, 3600)
    assert parse_limit("3/min") == Limit(3, 60)


def test_parse_limit_disabled_forms_return_none():
    for spec in ("", "   ", "off", "OFF", "disabled", "none", None):
        assert parse_limit(spec) is None, spec


def test_parse_limit_zero_is_treated_as_disabled_not_permanent_deny():
    assert parse_limit("0/minute") is None


def test_parse_limit_malformed_raises_loudly():
    for bad in ("abc", "10/", "/minute", "10/fortnight", "ten/minute"):
        with pytest.raises(ValueError, match="Invalid rate-limit spec"):
            parse_limit(bad)


# ---------------------------------------------------------------------------
# bucket_class_for
# ---------------------------------------------------------------------------

def test_bucket_class_for_routing():
    assert bucket_class_for("/api/admin/gc") == "gc"
    assert bucket_class_for("/api/admin/gc/") == "gc"
    # prefix lookalikes must NOT ride the gc class
    assert bucket_class_for("/api/admin/gcfoo") == "default"
    assert bucket_class_for("/api/objects/abcd") == "default"
    assert bucket_class_for("/api/commits") == "default"


def test_bucket_class_for_exemptions_and_non_api():
    for path in ("/api/health", "/docs", "/openapi.json", "/redoc", "/", "/index.html"):
        assert bucket_class_for(path) is None, path


# ---------------------------------------------------------------------------
# WindowRateLimiter behaviour (injectable clock — no sleeping)
# ---------------------------------------------------------------------------

class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _limiter(max_requests=2, window=60, clock=None):
    return WindowRateLimiter(
        limits={"gc": Limit(max_requests, window), "default": None},
        now_fn=(clock or FakeClock()),
    )


def test_allows_up_to_limit_then_denies_with_retry_after_in_window():
    clock = FakeClock()
    limiter = _limiter(max_requests=2, window=60, clock=clock)

    assert limiter.check("ip", "gc") is None      # 1
    assert limiter.check("ip", "gc") is None      # 2 = at limit
    retry = limiter.check("ip", "gc")             # 3 = over
    assert retry is not None
    assert 1 <= retry <= 60


def test_window_rollover_restores_capacity():
    clock = FakeClock()
    limiter = _limiter(max_requests=2, window=60, clock=clock)

    assert limiter.check("ip", "gc") is None
    assert limiter.check("ip", "gc") is None
    assert limiter.check("ip", "gc") is not None

    clock.now += 61                               # past the window boundary
    assert limiter.check("ip", "gc") is None
    assert limiter.check("ip", "gc") is None
    assert limiter.check("ip", "gc") is not None


def test_clients_are_isolated_per_key():
    limiter = _limiter(max_requests=1, window=60)
    assert limiter.check("alice", "gc") is None
    assert limiter.check("bob", "gc") is None     # alice's full window doesn't block bob
    assert limiter.check("alice", "gc") is not None


def test_classes_have_separate_budgets():
    limits = {"gc": Limit(1, 60), "default": Limit(1, 60)}
    limiter = WindowRateLimiter(limits=limits)
    assert limiter.check("ip", "gc") is None
    assert limiter.check("ip", "default") is None  # separate budget per class
    assert limiter.check("ip", "gc") is not None


def test_disabled_class_records_nothing_and_passes_through():
    clock = FakeClock()
    limiter = _limiter(clock=clock)
    for _ in range(50):                            # far beyond any conceivable cap
        assert limiter.check("ip", "default") is None
    assert limiter._buckets == {}                  # disabled classes store no state


def test_reset_clears_recorded_windows():
    limiter = _limiter(max_requests=1, window=60)
    assert limiter.check("ip", "gc") is None
    assert limiter.check("ip", "gc") is not None
    limiter.reset()
    assert limiter.check("ip", "gc") is None


# ---------------------------------------------------------------------------
# WS5.8: periodic pruning of stale buckets — unbounded growth under long uptime
# with many distinct rate-limit keys, otherwise nothing ever removes an entry.
# ---------------------------------------------------------------------------

def test_prune_removes_a_bucket_whose_window_has_long_expired():
    clock = FakeClock()
    limiter = _limiter(max_requests=5, window=60, clock=clock)
    limiter.check("stale-client", "gc")
    assert ("stale-client", "gc") in limiter._buckets

    # Past both the rate limit's own window AND the prune interval.
    clock.now += limiter._PRUNE_INTERVAL_SECONDS + 61
    limiter.check("other-client", "gc")  # any call piggybacks the sweep

    assert ("stale-client", "gc") not in limiter._buckets
    assert ("other-client", "gc") in limiter._buckets  # the fresh one survives


def test_prune_leaves_a_bucket_whose_window_is_still_active():
    clock = FakeClock()
    limiter = _limiter(max_requests=5, window=600, clock=clock)  # long window
    limiter.check("active-client", "gc")

    clock.now += limiter._PRUNE_INTERVAL_SECONDS + 1  # sweep runs...
    limiter.check("other-client", "gc")  # ...but active-client's 600s window hasn't expired

    assert ("active-client", "gc") in limiter._buckets


def test_prune_does_not_run_more_often_than_the_interval():
    clock = FakeClock()
    limiter = _limiter(max_requests=5, window=1, clock=clock)
    limiter.check("a", "gc")
    clock.now += 2  # a's 1s window is now expired, but the prune interval isn't
    limiter.check("b", "gc")
    assert ("a", "gc") in limiter._buckets  # not swept yet -- too soon since last prune


def test_prune_is_a_pure_memory_optimization_never_changes_limiting_behavior():
    """A key pruned mid-window (impossible in practice, since pruning only ever targets
    already-expired windows) would just start a fresh window on its next hit -- identical
    to a key that was never seen before. Prune interacting with `reset()` shouldn't leave
    the limiter in a state where an old prune clock confuses a later check either."""
    clock = FakeClock()
    limiter = _limiter(max_requests=1, window=60, clock=clock)
    limiter.check("ip", "gc")
    clock.now += limiter._PRUNE_INTERVAL_SECONDS + 61
    limiter.reset()
    assert limiter.check("ip", "gc") is None  # fresh window post-reset, not blocked


# ---------------------------------------------------------------------------
# env wiring
# ---------------------------------------------------------------------------

def test_build_limiter_from_env_defaults():
    limiter = build_limiter_from_env(env={})
    assert limiter._limits["gc"] == Limit(10, 60)   # destructive endpoint protected by default
    assert limiter._limits["default"] is None       # data plane opt-in


def test_build_limiter_from_env_overrides():
    limiter = build_limiter_from_env(
        env={"AV_RATE_LIMIT_GC": "off", "AV_RATE_LIMIT_DEFAULT": "500/minute"}
    )
    assert limiter._limits["gc"] is None
    assert limiter._limits["default"] == Limit(500, 60)


def test_build_limiter_from_env_malformed_fails_loudly():
    with pytest.raises(ValueError):
        build_limiter_from_env(env={"AV_RATE_LIMIT_GC": "banana"})


# ---------------------------------------------------------------------------
# RedisWindowRateLimiter, the cross-replica-safe backend. A fake async Redis client
# stands in for the real thing; the live TestClient-level proof (real Redis end to end)
# lives in tests/test_server.py behind the standard reachability skip.
# ---------------------------------------------------------------------------

import asyncio

from python.av_server.rate_limit import RedisWindowRateLimiter, build_redis_limiter_from_env


class _FakeAsyncRedis:
    """Implements just enough of redis.asyncio.Redis's surface for
    RedisWindowRateLimiter: EVAL (the INCR+EXPIRE script) and TTL. A real Lua INCR is
    simulated directly in Python — the script's ATOMICITY is Redis's own guarantee, not
    something a fake needs to re-prove; this fake only needs to produce the same
    observable counts/TTLs a real server would for the same call sequence."""

    def __init__(self):
        self._counts: dict[str, int] = {}
        self._ttls: dict[str, int] = {}
        self.raise_on_eval = False

    async def eval(self, script, numkeys, key, *args):
        if self.raise_on_eval:
            raise ConnectionError("simulated Redis outage")
        self._counts[key] = self._counts.get(key, 0) + 1
        if self._counts[key] == 1:
            self._ttls[key] = int(args[0])
        return self._counts[key]

    async def ttl(self, key):
        return self._ttls.get(key, -2)

    async def delete(self, key):
        self._counts.pop(key, None)
        self._ttls.pop(key, None)


def _run(coro):
    return asyncio.run(coro)


def test_redis_limiter_allows_then_blocks_over_threshold():
    fake = _FakeAsyncRedis()
    limiter = RedisWindowRateLimiter(fake, limits={"gc": Limit(2, 60)}, now_fn=lambda: 1000.0)
    assert _run(limiter.check("ip1", "gc")) is None
    assert _run(limiter.check("ip1", "gc")) is None
    retry_after = _run(limiter.check("ip1", "gc"))
    assert retry_after is not None and retry_after > 0


def test_redis_limiter_isolates_by_client_key_and_bucket():
    fake = _FakeAsyncRedis()
    limiter = RedisWindowRateLimiter(fake, limits={"gc": Limit(1, 60)}, now_fn=lambda: 1000.0)
    assert _run(limiter.check("ip1", "gc")) is None
    # A different client key, or a different bucket, must not share ip1's count.
    assert _run(limiter.check("ip2", "gc")) is None
    assert _run(limiter.check("ip1", "gc")) is not None


def test_redis_limiter_disabled_bucket_never_calls_redis():
    fake = _FakeAsyncRedis()
    limiter = RedisWindowRateLimiter(fake, limits={"gc": None}, now_fn=lambda: 1000.0)
    assert _run(limiter.check("ip1", "gc")) is None
    assert fake._counts == {}  # no round trip attempted at all


def test_redis_limiter_new_window_resets_the_count():
    fake = _FakeAsyncRedis()
    clock = {"t": 1000.0}
    limiter = RedisWindowRateLimiter(fake, limits={"gc": Limit(1, 60)}, now_fn=lambda: clock["t"])
    assert _run(limiter.check("ip1", "gc")) is None
    assert _run(limiter.check("ip1", "gc")) is not None  # same 60s window, blocked
    clock["t"] += 61  # a new window bucket
    assert _run(limiter.check("ip1", "gc")) is None  # fresh window, allowed again


def test_redis_limiter_fails_open_on_redis_error():
    """The load-bearing safety property: a degraded/unreachable Redis must never turn
    into an outage for every other request — same posture as redis_cache.py's
    check_hash_exists()."""
    fake = _FakeAsyncRedis()
    fake.raise_on_eval = True
    limiter = RedisWindowRateLimiter(fake, limits={"gc": Limit(1, 60)}, now_fn=lambda: 1000.0)
    assert _run(limiter.check("ip1", "gc")) is None
    assert _run(limiter.check("ip1", "gc")) is None  # still None -- never blocks on error


def test_redis_limiter_reset_is_explicitly_unsupported():
    fake = _FakeAsyncRedis()
    limiter = RedisWindowRateLimiter(fake, limits={"gc": Limit(1, 60)})
    with pytest.raises(NotImplementedError):
        limiter.reset()


def test_build_redis_limiter_from_env_same_defaults_as_memory_backend():
    fake = _FakeAsyncRedis()
    limiter = build_redis_limiter_from_env(fake, env={})
    assert limiter._limits["gc"] == Limit(10, 60)
    assert limiter._limits["default"] is None


def test_auth_failures_are_limited_by_default_and_configurable():
    from python.av_server.rate_limit import AUTH_DEFAULT

    assert build_limiter_from_env(env={})._limits["auth"] == Limit(20, 60) and AUTH_DEFAULT == "20/minute"
    assert build_limiter_from_env(env={"AV_AUTH_RATE_LIMIT": "5/minute"})._limits["auth"] == Limit(5, 60)
    assert build_limiter_from_env(env={"AV_AUTH_RATE_LIMIT": ""})._limits["auth"] is None
