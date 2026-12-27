from __future__ import annotations

from av_driver.cache.memory import MAX_PIECE, MemoryCache


def test_least_recently_used_pieces_go_first_within_the_byte_budget():
    m = MemoryCache(100)
    assert m.put("a", b"x" * 40) and m.put("b", b"y" * 40)
    assert m.get("a") == b"x" * 40  # a is now the most recent
    assert m.put("c", b"z" * 40) and m.get("b") is None and m.get("a") and m.get("c")
    assert m.used == 80 and (m.hits, m.misses) == (3, 1)


def test_too_big_pieces_are_not_kept_and_replacing_is_counted_once():
    m = MemoryCache(2 * MAX_PIECE)
    assert m.put("big", b"x" * (MAX_PIECE + 1)) is False and MemoryCache(10).put("a", b"x" * 11) is False
    assert m.put("a", b"x" * 10) and m.put("a", b"y" * 5) and m.used == 5 and m.get("a") == b"y" * 5


def test_drop_and_clear_give_the_memory_back():
    m = MemoryCache(100)
    m.put("a", b"x" * 30)
    m.put("b", b"y" * 30)
    m.drop("a")
    m.drop("missing")
    assert m.used == 30
    m.clear()
    assert m.used == 0 and m.get("b") is None
