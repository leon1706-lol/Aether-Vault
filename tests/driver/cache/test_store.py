"""The object cache: rights, verification, eviction, repair."""
from __future__ import annotations

import shutil
import hashlib
import os

import pytest

from av_driver.cache.store import Cache
from av_driver.errors import DriverError, errno_name


def make_file(tmp_path, data, name="in"):
    path = tmp_path / name
    path.write_bytes(data)
    return path, hashlib.sha256(data).hexdigest()


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def cache(tmp_path, clock):
    c = Cache(tmp_path / "cache", budget_bytes=10_000, clock=clock)
    yield c
    c.close()


def put(cache, tmp_path, data, scope="a", name=None):
    path, digest = make_file(tmp_path, data, name or digest_name(data))
    cache.adopt(path, digest, scope)
    return digest


def digest_name(data):
    return "src-" + hashlib.sha256(data).hexdigest()[:8]


def test_an_adopted_object_is_stored_under_its_digest_and_readable_by_its_scope(cache, tmp_path):
    digest = put(cache, tmp_path, b"hello" * 100)
    with cache.reading("a", digest) as path:
        assert path.read_bytes() == b"hello" * 100 and path == cache.root / "objects" / digest[:2] / digest[2:]
    assert cache.stats()["objects"] == 1 and cache.used() == 500


def test_a_file_that_does_not_match_its_digest_is_refused(cache, tmp_path):
    path, digest = make_file(tmp_path, b"one")
    other, _ = make_file(tmp_path, b"two", "two")
    with pytest.raises(DriverError) as caught:
        cache.adopt(other, digest, "a")
    assert caught.value.exit_code == 26 and cache.stats()["objects"] == 0


def test_a_scope_without_a_grant_gets_nothing_even_when_the_bytes_are_there(cache, tmp_path):
    digest = put(cache, tmp_path, b"secret" * 10, scope="alice")
    assert cache.open("bob", digest) is None and cache.may_read("bob", digest) is False
    with cache.reading("bob", digest) as path:
        assert path is None
    cache.grant("bob", digest)  # bob proved he may read it through his own commit
    assert cache.open("bob", digest) is not None


def test_a_grant_ends_by_expiry_revocation_and_logout(cache, tmp_path, clock):
    digest = put(cache, tmp_path, b"x" * 50)
    cache.grant("b", digest, ttl=100)
    clock.now += 99
    assert cache.may_read("b", digest) is True
    clock.now += 2
    assert cache.may_read("b", digest) is False and cache.expire_grants() == 1
    cache.revoke("a")
    assert cache.open("a", digest) is None and cache.stats()["grants"] == 0
    assert cache.expire_grants() == 0


def test_a_damaged_file_is_quarantined_and_never_served(cache, tmp_path):
    digest = put(cache, tmp_path, b"good" * 100)
    path = cache.path_of(digest)
    stamp = path.stat()
    path.write_bytes(b"evil" * 100)  # same size, other bytes
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))  # and the same date: only hashing can tell
    assert cache.open("a", digest) is not None  # hashed on arrival; a damaged copy is found at the next start
    cache._checked.clear()  # a new runtime
    assert cache.open("a", digest) is None
    assert not path.exists() and cache.stats()["quarantined"] == 1 and cache.stats()["objects"] == 0
    put(cache, tmp_path, b"good" * 100)  # fetched again
    assert cache.open("a", digest) is not None


def test_a_changed_date_is_rechecked_at_once_in_every_mode(tmp_path, clock):
    for mode in ("session", "always", "stamp"):
        c = Cache(tmp_path / mode, budget_bytes=10_000, verify=mode, clock=clock)
        data = b"abc" * 50
        path, digest = make_file(tmp_path, data, f"date-{mode}")
        c.adopt(path, digest, "a")
        stored = c.path_of(digest)
        written = stored.stat().st_mtime_ns
        stored.write_bytes(b"xyz" * 50)  # same size, new date
        os.utime(stored, ns=(written + 10**9, written + 10**9))  # one tick of the file system may hold both writes
        assert c.open("a", digest) is None
        c.close()


def test_a_file_of_the_wrong_size_is_damaged_in_every_mode(tmp_path, clock):
    for mode in ("session", "always", "stamp"):
        c = Cache(tmp_path / mode, budget_bytes=10_000, verify=mode, clock=clock)
        data = b"abc" * 50
        path, digest = make_file(tmp_path, data, f"src-{mode}")
        c.adopt(path, digest, "a")
        c.path_of(digest).write_bytes(data[:-1])
        assert c.open("a", digest) is None
        c.close()


def test_a_vanished_file_is_forgotten(cache, tmp_path):
    digest = put(cache, tmp_path, b"gone" * 10)
    cache.path_of(digest).unlink()
    assert cache.open("a", digest) is None and cache.stats()["objects"] == 0


def test_session_mode_hashes_once_per_run_and_always_mode_every_time(tmp_path, clock, monkeypatch):
    import av_driver.cache.store as mod

    calls = []
    real = mod._hash_file
    monkeypatch.setattr(mod, "_hash_file", lambda p: calls.append(p) or real(p))
    for mode, expected in (("session", 0), ("always", 3)):
        c = Cache(tmp_path / mode, budget_bytes=10_000, verify=mode, clock=clock)
        path, digest = make_file(tmp_path, mode.encode() * 30, f"s-{mode}")
        c.adopt(path, digest, "a")
        calls.clear()
        for _ in range(3):
            with c.reading("a", digest):
                pass
        assert len(calls) == expected, mode
        c.close()


def test_a_new_runtime_hashes_again_in_session_mode_but_trusts_the_stamp_in_stamp_mode(tmp_path, clock, monkeypatch):
    import av_driver.cache.store as mod

    data = b"stamp" * 40
    path, digest = make_file(tmp_path, data)
    first = Cache(tmp_path / "c", budget_bytes=10_000, verify="stamp", clock=clock)
    first.adopt(path, digest, "a")
    first.close()
    calls = []
    real = mod._hash_file
    monkeypatch.setattr(mod, "_hash_file", lambda p: calls.append(p) or real(p))
    second = Cache(tmp_path / "c", budget_bytes=10_000, verify="stamp", clock=clock)
    assert second.open("a", digest) is not None and calls == []  # unchanged size and date: trusted
    second.path_of(digest).write_bytes(b"other" * 40)  # changes size or date
    os.utime(second.path_of(digest), ns=(1, 1))
    assert second.open("a", digest) is None and len(calls) == 1
    second.close()

    third = Cache(tmp_path / "c", budget_bytes=10_000, verify="session", clock=clock)
    put(third, tmp_path, data, name="again")
    third.close()
    fourth = Cache(tmp_path / "c", budget_bytes=10_000, verify="session", clock=clock)
    calls.clear()
    assert fourth.open("a", digest) is not None and len(calls) == 1
    fourth.close()


def test_an_unknown_verify_mode_and_a_bad_key_are_refused(tmp_path):
    with pytest.raises(DriverError):
        Cache(tmp_path / "x", budget_bytes=1, verify="never")
    c = Cache(tmp_path / "y", budget_bytes=1)
    for key in ("short", "G" * 64, "../" + "a" * 61):
        with pytest.raises(DriverError):
            c.path_of(key)
    c.close()


def test_the_least_used_entries_go_first_and_a_scan_cannot_push_out_a_reused_one(cache, tmp_path, clock):
    hot = put(cache, tmp_path, b"h" * 3000)
    for _ in range(3):
        clock.now += 1
        with cache.reading("a", hot):
            pass
    scans = []
    for k in range(3):
        clock.now += 1
        scans.append(put(cache, tmp_path, bytes([65 + k]) * 3000))
    assert cache.used() <= 10_000
    assert cache.path_of(hot).is_file() and not cache.path_of(scans[0]).is_file()  # the oldest single-read entry went


def test_pinned_and_open_entries_survive_eviction(cache, tmp_path, clock):
    pinned = put(cache, tmp_path, b"p" * 3000)
    cache.pin("keep", pinned)
    open_one = put(cache, tmp_path, b"o" * 3000)
    lease = cache.open("a", open_one)
    other = put(cache, tmp_path, b"x" * 3000)
    assert cache.evict(0) == [other]
    assert cache.path_of(pinned).is_file() and cache.path_of(open_one).is_file()
    lease.close()
    lease.close()  # closing twice is harmless
    cache.unpin("keep", pinned)
    assert set(cache.evict(0)) == {pinned, open_one}
    cache.unpin("nothing")


def test_two_leases_on_one_entry_protect_it_until_both_close(cache, tmp_path):
    digest = put(cache, tmp_path, b"l" * 500)
    one, two = cache.open("a", digest), cache.open("a", digest)
    one.close()
    assert cache.evict(0) == [] and cache.stats()["leases"] == 1
    two.close()
    assert cache.evict(0) == [digest]


def test_priority_decides_before_use(cache, tmp_path, clock):
    important = put(cache, tmp_path, b"i" * 3000)
    cache.set_priority(important, 5)
    clock.now += 10
    plain = put(cache, tmp_path, b"n" * 3000)
    assert cache.evict(3000) == [plain]
    cache.unpin("x", None)


def test_an_object_larger_than_the_budget_is_not_cached(cache, tmp_path):
    assert cache.reserve(10_001) is False
    path, digest = make_file(tmp_path, b"z" * 10_001)
    with pytest.raises(DriverError) as caught:
        cache.adopt(path, digest, "a")
    assert caught.value.reason == "disk_full" and errno_name("disk_full") == "ENOSPC"


def test_when_everything_left_is_protected_there_is_no_room(cache, tmp_path):
    held = put(cache, tmp_path, b"h" * 9000)
    cache.pin("p", held)
    assert cache.reserve(2000) is False
    path, digest = make_file(tmp_path, b"n" * 2000)
    with pytest.raises(DriverError):
        cache.adopt(path, digest, "a")
    assert cache.path_of(held).is_file()


def test_free_disk_space_is_kept_for_the_user(tmp_path, clock):
    free = [10_000]
    c = Cache(tmp_path / "c", budget_bytes=100_000, min_free_bytes=5000, clock=clock, free_bytes=lambda p: free[0])
    assert c.reserve(4000) is True and c.reserve(5001) is False
    path, digest = make_file(tmp_path, b"f" * 6000)
    with pytest.raises(DriverError):
        c.adopt(path, digest, "a")
    c.close()


def test_a_quota_limits_what_one_scope_holds(cache, tmp_path):
    cache.set_quota("job", 1000)
    put(cache, tmp_path, b"1" * 600, scope="job")
    path, digest = make_file(tmp_path, b"2" * 600)
    with pytest.raises(DriverError) as caught:
        cache.adopt(path, digest, "job")
    assert caught.value.reason == "quota_exceeded" and caught.value.exit_code == 15
    cache.adopt(path, digest, "other")  # other scopes are not limited
    first = hashlib.sha256(b"1" * 600).hexdigest()
    cache.adopt(make_file(tmp_path, b"1" * 600, "again")[0], first, "job")  # what it already holds costs nothing more
    assert cache.usage("job") == 600
    cache.set_quota("job", None)
    cache.adopt(path, digest, "job")
    assert cache.usage("job") == 1200


def test_verify_all_finds_damage_and_missing_files(cache, tmp_path):
    a, b, c = (put(cache, tmp_path, bytes([k]) * 400) for k in (1, 2, 3))
    cache.path_of(b).write_bytes(b"\x09" * 400)
    cache.path_of(c).unlink()
    report = cache.verify_all()
    assert report == {"checked": 2, "damaged": [b], "missing": [c]}
    assert cache.stats()["objects"] == 1 and cache.path_of(a).is_file()
    assert cache.verify_all(cancelled=lambda: True)["checked"] == 0


def test_a_lost_index_is_rebuilt_from_the_files_without_any_rights(cache, tmp_path):
    digest = put(cache, tmp_path, b"keep" * 50)
    cache.pin("p", digest)
    assert cache.rebuild_index() == 1
    stats = cache.stats()
    assert stats["objects"] == 1 and stats["grants"] == 0 and stats["pins"] == 0
    assert cache.open("a", digest) is None  # nobody may read it until they show they may
    cache.grant("a", digest)
    assert cache.open("a", digest) is not None


def test_a_corrupt_index_file_is_replaced_not_fatal(tmp_path, clock):
    root = tmp_path / "c"
    first = Cache(root, budget_bytes=1000, clock=clock)
    first.close()
    (root / "index.sqlite").write_bytes(b"this is not a database" * 100)
    for suffix in ("-wal", "-shm"):
        (root / f"index.sqlite{suffix}").unlink(missing_ok=True)
    second = Cache(root, budget_bytes=1000, clock=clock)
    assert second.stats()["objects"] == 0
    second.close()


def test_a_second_adopt_of_the_same_object_just_adds_a_grant(cache, tmp_path):
    digest = put(cache, tmp_path, b"s" * 700)
    path, _ = make_file(tmp_path, b"s" * 700, "again")
    cache.adopt(path, digest, "b")
    assert cache.stats()["objects"] == 1 and cache.may_read("b", digest) and cache.used() == 700


def test_a_lease_works_as_a_context_and_the_partial_folder_is_inside_the_cache(cache, tmp_path):
    digest = put(cache, tmp_path, b"c" * 200)
    with cache.open("a", digest) as lease:
        assert lease.path.is_file() and cache.stats()["leases"] == 1
    assert cache.stats()["leases"] == 0 and cache.partial_dir() == cache.root / "partial"


def test_rebuilding_ignores_leftovers_that_are_not_objects(cache, tmp_path):
    digest = put(cache, tmp_path, b"r" * 200)
    (cache.path_of(digest).parent / "half.tmp.1.2").write_bytes(b"x")
    (cache.root / "objects" / "ab" / "dir").mkdir(parents=True)
    assert cache.rebuild_index() == 1


def test_nothing_says_an_object_is_cached_once_it_is_gone(cache, tmp_path, clock):
    """Found by a real run: grants outlived the object, so a warm-up believed damaged data was still there."""
    gone, damaged, dropped, missing = (put(cache, tmp_path, bytes([k]) * 600) for k in (1, 2, 3, 4))
    cache.path_of(damaged).write_bytes(b"\x09" * 600)
    cache.path_of(missing).unlink()
    cache._checked.clear()
    assert cache.verify_all()["damaged"] == [damaged]
    assert cache.open("a", missing) is None
    cache.evict(0)
    for digest in (gone, damaged, dropped, missing):
        assert cache.may_read("a", digest) is False
    assert cache.stats()["grants"] == 0


def test_a_timed_pin_protects_until_it_ends(tmp_path, clock):
    c = Cache(tmp_path / "t", budget_bytes=100_000, clock=clock)
    path, digest = make_file(tmp_path, b"job" * 100, "job")
    c.adopt(path, digest, "a")
    c.pin("job", digest, ttl=50)
    assert c.evict(0) == []
    clock.now += 51
    assert c.evict(0) == [digest]  # the job's hold ended by itself
    path, digest = make_file(tmp_path, b"keep" * 100, "keep")
    c.adopt(path, digest, "a")
    c.pin("forever", digest)
    clock.now += 10**9
    assert c.evict(0) == []
    c.close()


def test_a_local_object_is_copied_where_no_second_name_can_be_made(tmp_path, monkeypatch):
    import hashlib
    import os

    from av_driver.cache.store import Cache

    def refuse(*_):
        raise OSError("another disk")

    monkeypatch.setattr(os, "link", refuse)
    source = tmp_path / "object"
    source.write_bytes(b"kept on another disk")
    cache = Cache(tmp_path / "cache", budget_bytes=1 << 20)
    stored = cache.adopt_local(source, hashlib.sha256(b"kept on another disk").hexdigest(), "me")
    assert stored.read_bytes() == b"kept on another disk" and source.exists()
    cache.close()


def test_a_cache_folder_that_vanishes_is_filled_again(cache, tmp_path):
    digest = put(cache, tmp_path, b"unplugged" * 10)
    shutil.rmtree(cache.root / "objects")
    assert cache.open("a", digest) is None
    assert put(cache, tmp_path, b"unplugged" * 10) == digest
    with cache.open("a", digest) as held:
        assert held.path.read_bytes() == b"unplugged" * 10


def test_the_running_total_stays_the_sum_of_the_objects(cache, tmp_path):
    def summed():
        return cache._db.execute("select coalesce(sum(size),0) from objects").fetchone()[0]

    first = put(cache, tmp_path, b"a" * 100)
    put(cache, tmp_path, b"b" * 50)
    put(cache, tmp_path, b"a" * 100, scope="other", name="again")
    assert cache.used() == summed() == 150
    cache.path_of(first).unlink()
    assert cache.open("a", first) is None  # found gone: its row goes
    assert cache.used() == summed() == 50
    assert cache.rebuild_index() == 1 and cache.used() == summed() == 50
    cache.evict(0)
    assert cache.used() == summed() == 0


def test_an_index_without_a_total_gets_one_from_what_it_holds(tmp_path, clock):
    before = Cache(tmp_path / "cache", budget_bytes=10_000, clock=clock)
    put(before, tmp_path, b"c" * 70)
    for statement in ("drop trigger objects_added", "drop trigger objects_gone", "drop trigger objects_resized", "drop table total"):
        before._db.execute(statement)
    before.close()
    after = Cache(tmp_path / "cache", budget_bytes=10_000, clock=clock)
    assert after.used() == 70
    after.close()
