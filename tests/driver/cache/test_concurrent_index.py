"""The cache index under many threads at once."""
from __future__ import annotations

import hashlib
import threading

from av_driver.cache.store import Cache


def test_many_threads_use_the_index_at_once(tmp_path):
    cache = Cache(tmp_path / "cache", budget_bytes=1 << 30)
    digests = []
    for n in range(20):
        source = tmp_path / f"s{n}"
        source.write_bytes(bytes([n]) * 100)
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        cache.adopt(source, digest, "scope")
        digests.append(digest)
    failures: list[BaseException] = []

    def work(seed: int) -> None:
        try:
            for step in range(150):
                digest = digests[(seed + step) % len(digests)]
                assert cache.may_read("scope", digest)
                cache.grant("scope", digest)
                lease = cache.open("scope", digest)
                assert lease is not None and lease.path.name in str(cache.path_of(digest))
                lease.close()
                cache.used()
                cache.usage("scope")
        except BaseException as exc:
            failures.append(exc)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(32)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(120)
    assert not failures, failures[:3]
    cache.close()


def test_readers_that_share_one_download_all_store_it(tmp_path):
    """The engine hands every waiting reader the same file; all of them move it into the cache."""
    cache = Cache(tmp_path / "cache", budget_bytes=1 << 30)
    for round_ in range(20):
        data = bytes([round_]) * 300_000
        digest = hashlib.sha256(data).hexdigest()
        source = tmp_path / f"download{round_}"
        source.write_bytes(data)
        failures: list[BaseException] = []

        def store(source=source, digest=digest, data=data, failures=failures) -> None:
            try:
                assert cache.adopt(source, digest, "scope", move=True).read_bytes() == data
            except BaseException as exc:
                failures.append(exc)

        threads = [threading.Thread(target=store) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        assert not failures, failures[:2]
        assert not source.exists() and cache.may_read("scope", digest)
    cache.close()
