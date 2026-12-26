"""Pieces read lately stay open, without keeping a right that was taken away or room that is needed."""
from __future__ import annotations

import hashlib

import pytest

from av_driver.cache import service as service_mod
from av_driver.cache import store


class NoDownloads:
    def __init__(self, folder):
        self.dest_dir = folder


@pytest.fixture
def area(tmp_path):
    cache = store.Cache(tmp_path / "cache", budget_bytes=10_000)
    service = service_mod.ObjectService(cache, NoDownloads(cache.partial_dir()), "me")  # type: ignore[arg-type]

    def add(data: bytes) -> str:
        path = tmp_path / "in"
        path.write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        cache.adopt(path, digest, "me")
        return digest

    yield cache, service, add
    cache.close()


def test_a_second_read_does_not_open_the_piece_again(area, monkeypatch):
    cache, service, add = area
    digest = add(b"abcdefgh")
    assert service.read(digest, 8, 0, 4) == b"abcd"
    monkeypatch.setattr(cache, "open", lambda *a: pytest.fail("opened again"))
    assert service.read(digest, 8, 4, 99) == b"efgh"
    assert cache.stats()["leases"] == 1


def test_a_right_taken_away_ends_reading_at_once(area):
    cache, service, add = area
    digest = add(b"abcdefgh")
    service.read(digest, 8, 0, 8)
    cache.revoke("me")
    assert service._read_open(digest, 0, 8) is None


def test_needing_room_lets_go_of_the_pieces(area):
    cache, service, add = area
    digest = add(b"x" * 100)
    service.read(digest, 100, 0, 1)
    assert cache.evict(0) == [digest] and not cache.path_of(digest).exists()


def test_only_the_last_few_stay_open_and_close_releases_all(area):
    cache, service, add = area
    for n in range(service_mod.KEPT_OPEN + 3):
        service.read(add(bytes([n]) * 10), 10, 0, 1)
    assert cache.stats()["leases"] == service_mod.KEPT_OPEN
    service.close()
    assert cache.stats()["leases"] == 0


def test_always_checking_keeps_nothing_open(tmp_path):
    cache = store.Cache(tmp_path / "cache", budget_bytes=10_000, verify="always")
    service = service_mod.ObjectService(cache, NoDownloads(cache.partial_dir()), "me")  # type: ignore[arg-type]
    path = tmp_path / "in"
    path.write_bytes(b"abc")
    digest = hashlib.sha256(b"abc").hexdigest()
    cache.adopt(path, digest, "me")
    assert service.read(digest, 3, 0, 3) == b"abc" and cache.stats()["leases"] == 0
    cache.close()


def test_a_file_another_program_holds_is_kept(area, monkeypatch):
    cache, _service, add = area
    digest = add(b"x" * 100)

    def held(self, missing_ok=False):
        raise PermissionError("in use")

    monkeypatch.setattr(type(cache.path_of(digest)), "unlink", held)
    assert cache.evict(0) == [] and cache.stats()["objects"] == 1
