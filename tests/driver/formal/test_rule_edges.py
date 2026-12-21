"""Edges of the pure Driver rules that the generated Lean cases cannot express (negative numbers, unknown events)."""
from __future__ import annotations

import itertools

import pytest

from av_driver.rules import hydration, ipcauth, lifecycle, names, readplan


@pytest.mark.parametrize("args", [([1], -1, 1), ([1], 0, -1), ([1, -2], 0, 1)])
def test_negative_numbers_are_refused_by_the_read_planner(args):
    with pytest.raises(ValueError):
        readplan.plan_read(*args)


def test_may_start_is_the_same_gate_as_the_start_event():
    for phase, off in itertools.product((lifecycle.NOT_INSTALLED, lifecycle.INACTIVE, lifecycle.ACTIVE), (False, True)):
        state = (phase, False, off)
        assert lifecycle.may_start(state) == lifecycle.step(state, "start")[1]
    assert lifecycle.may_start((lifecycle.ACTIVE, False, False)) and not lifecycle.may_start((lifecycle.ACTIVE, False, True))


def test_an_unknown_lifecycle_event_is_an_error_not_a_silent_no_op():
    with pytest.raises(ValueError):
        lifecycle.step(lifecycle.INIT, "reboot")


def test_a_ready_piece_never_serves_other_bytes_even_after_evict_and_refetch():
    state = hydration.run(5, [("fetch",), ("arrive", 5), ("check",)])
    assert hydration.can_serve(state)
    state = hydration.run(5, [("evict",), ("fetch",), ("arrive", 6), ("check",)], state)
    assert state == (hydration.FAILED, None) and not hydration.can_serve(state)
    assert hydration.run(5, [("retry",), ("fetch",), ("arrive", 5), ("check",)], state) == (hydration.READY, 5)


def test_lookup_returns_the_trees_own_tuple_and_rejects_separators_and_nul():
    tree = [("a", "b"), ("a",)]
    assert names.lookup(tree, ["a", "b"]) == ("a", "b") and names.lookup(tree, ["a", "c"]) is None
    for bad in (["a/b"], ["a\0"], [""], [".."], ["."], []):
        assert names.lookup(tree + [tuple(bad)], bad) is None


def test_case_collisions_use_the_given_fold_only():
    tree = [("Ab",), ("aB",), ("c",)]
    assert names.case_collisions(str.lower, tree) == [(("Ab",), ("aB",)), (("aB",), ("Ab",))]
    assert names.case_collisions(lambda s: s, tree) == []
    assert names.case_collisions(str.casefold, [("Straße",), ("STRASSE",)]) == [(("Straße",), ("STRASSE",)), (("STRASSE",), ("Straße",))]


def test_the_nonce_memory_is_bounded_and_a_full_memory_refuses():
    seen: list = []
    verdicts = []
    for nonce in range(5):
        verdict, seen = ipcauth.decide(10, 3, seen, nonce, 100, 100, True)
        verdicts.append(verdict)
    assert verdicts == ["accept", "accept", "accept", "busy", "busy"] and len(seen) == 3
    verdict, seen = ipcauth.decide(10, 3, seen, 9, 200, 200, True)  # the old entries have expired by then
    assert verdict == "accept" and seen == [(9, 200)]


def test_a_replay_is_refused_while_fresh_and_when_stale():
    verdict, seen = ipcauth.decide(5, 10, [], 1, 100, 100, True)
    assert verdict == "accept"
    assert ipcauth.decide(5, 10, seen, 1, 100, 103, True)[0] == "replay"
    assert ipcauth.decide(5, 10, seen, 1, 100, 106, True)[0] == "stale"
    assert ipcauth.decide(5, 10, seen, 1, 100, 103, False)[0] == "bad_mac"
