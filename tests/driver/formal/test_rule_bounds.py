"""The bounds of the small rules that decide limits, promises, hints and pieces."""
from __future__ import annotations

from av_driver.rules import config, connections, guarantee, hints, hydration


def test_bounds_of_the_small_rules():
    table = {"workers": (1, 8)}
    assert config.all_ok(table, [("workers", 8)]) and not config.all_ok(table, [("workers", 9)])
    assert not config.entry_ok(table, "unknown", 1)
    assert connections.ranges(10, 0) == [] and connections.ranges(10, 4) == [(0, 4), (4, 8), (8, 10)]
    assert guarantee.may_fetch(guarantee.ON_DEMAND) and not guarantee.may_fetch(guarantee.OFFLINE)
    assert hints.ahead(hints.RANDOM, [1, 1], 0, 9, 9) == []
    assert hydration.run("d", [("fetch",), ("fail",)]) == (hydration.FAILED, None)
