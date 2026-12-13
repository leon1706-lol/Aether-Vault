"""RedisCache: every Redis failure must degrade to 'verify with the database', never raise."""
import asyncio
import logging

import pytest

from python.av_server.redis_cache import RedisCache, _filter_name


class Client:
    def __init__(self, fail=False, replies=None):
        self.fail, self.replies, self.calls = fail, list(replies or []), []

    async def execute_command(self, *args):
        self.calls.append(args)
        if self.fail:
            raise ConnectionError("redis down")
        return self.replies.pop(0) if self.replies else 1

    async def delete(self, name):
        if self.fail:
            raise ConnectionError("redis down")

    async def ping(self):
        if self.fail:
            raise ConnectionError("redis down")


def cache_with(client):
    cache = RedisCache()
    cache._client = client
    return cache


def run(coro):
    return asyncio.run(coro)


def test_filter_names():
    assert _filter_name(None) == "av:hash_filter" and _filter_name("t1") == "av:hash_filter:t1"


def test_a_failed_init_turns_the_filter_off_and_everything_fails_open(caplog):
    cache = cache_with(Client(fail=True))
    with caplog.at_level(logging.WARNING):
        run(cache.init_filter())
    assert cache._bloom_available is False
    run(cache.add_hash("a" * 64))
    assert run(cache.check_hash_exists("a" * 64)) is True
    run(cache.add_hashes(["a" * 64]))
    assert run(cache.check_hashes_exist(["a" * 64])) == {"a" * 64: True}
    assert run(cache.check_hashes_exist([])) == {}


def test_each_operation_logs_and_survives_a_redis_error(caplog):
    cache = cache_with(Client(fail=True))
    with caplog.at_level(logging.ERROR):
        run(cache.add_hash("a" * 64))
        assert run(cache.check_hash_exists("a" * 64, "t")) is True
        run(cache.add_hashes(["a" * 64]))
        assert run(cache.check_hashes_exist(["a" * 64], "t")) == {"a" * 64: True}
        run(cache.reset_filter("t"))
    assert caplog.text.count("Failed") + caplog.text.count("failed") >= 4
    with pytest.raises(ConnectionError):
        run(cache.ping())


def test_batched_adds_and_tenant_aware_lookups():
    hashes = [f"{i:064x}" for i in range(1500)]
    client = Client()
    cache = cache_with(client)
    run(cache.add_hashes(iter(hashes), tenant_id="t"))
    assert [len(c) - 2 for c in client.calls] == [1000, 500]
    client = Client(replies=[[1, 0], [0]])
    cache = cache_with(client)
    found = run(cache.check_hashes_exist(["a" * 64, "b" * 64], tenant_id="t"))
    assert found == {"a" * 64: True, "b" * 64: False}
    client = Client(replies=[1])
    assert run(cache_with(client).check_hash_exists("a" * 64, "t")) is True and len(client.calls) == 1
