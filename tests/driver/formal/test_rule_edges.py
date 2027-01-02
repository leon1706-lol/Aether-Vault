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


def test_retry_schedule_edges():
    from av_driver.rules import retry

    assert retry.schedule(5, 250, 8000, 60000) == [250, 500, 1000, 2000]
    assert retry.schedule(5, 250, 8000, 1750) == [250, 500, 1000]  # exactly the total is allowed, one more is not
    assert retry.schedule(5, 250, 8000, 1749) == [250, 500]
    assert retry.schedule(1, 250, 8000, 99999) == [] and retry.schedule(0, 250, 8000, 99999) == []
    assert retry.schedule(12, 1000, 3000, 10**6) == [1000, 2000, 3000, 3000, 3000, 3000, 3000, 3000, 3000, 3000, 3000]
    assert retry.ceiling(250, 8000, 0) == 250 and retry.ceiling(250, 8000, 10) == 8000
    assert [retry.retryable(s) for s in (0, 200, 401, 403, 404, 408, 429, 500, 501, 502, 503, 504)] == [
        True, False, False, False, False, True, True, True, False, True, True, True]


def test_bandwidth_edges():
    from av_driver.rules import bandwidth

    assert bandwidth.step(100, 2, 40, ("tick", 10)) == (60, 0)
    assert bandwidth.step(100, 2, 90, ("tick", 10)) == (100, 0)  # capped at the burst
    assert bandwidth.step(100, 2, 50, ("take", 50)) == (0, 50)  # exactly what is there is granted
    assert bandwidth.step(100, 2, 49, ("take", 50)) == (49, 0)  # all or nothing
    assert bandwidth.run(100, 2, 100, [("take", 60), ("take", 60), ("tick", 10), ("take", 60)]) == (0, 120)
    assert bandwidth.run(100, 2, 0, []) == (0, 0)


def test_admission_edges():
    from av_driver.rules import admission

    assert admission.admit(2, 100, 1, 50, 50) is True and admission.admit(2, 100, 1, 50, 51) is False
    assert admission.admit(2, 100, 2, 0, 1) is False  # no free worker
    assert admission.admit(2, 100, 0, 0, 500) is True and admission.admit(2, 100, 1, 0, 500) is False  # oversized: alone only
    assert admission.admit(0, 100, 0, 0, 1) is False
    assert admission.pick([]) is None and admission.pick([2, 0, 1, 0]) == 1 and admission.pick([3, 3]) == 0
    assert (admission.FOREGROUND, admission.WARM, admission.READAHEAD, admission.BACKGROUND) == (0, 1, 2, 3)


def test_coalesce_edges():
    from av_driver.rules import coalesce

    assert coalesce.step((0, False), "join") == ((1, True), "start")
    assert coalesce.step((1, True), "join") == ((2, True), "none")
    assert coalesce.step((2, True), "leave") == ((1, True), "none")
    assert coalesce.step((1, True), "leave") == ((0, False), "cancel")
    assert coalesce.step((0, False), "leave") == ((0, False), "none")
    assert coalesce.step((3, True), "finish") == ((0, False), "deliver")
    assert coalesce.step((0, False), "finish") == ((0, False), "none")
    assert coalesce.step((1, True), "nonsense") == ((1, True), "none")


def test_eviction_edges():
    from av_driver.rules import eviction

    entries = [(12, False), (8, True), (10, False), (5, False)]
    assert eviction.plan(entries, 10) == [0, 2, 3]  # 35 -> 23 -> 13 -> 8: the last drop is needed because 13 is still over
    assert eviction.plan(entries, 100) == []
    assert eviction.plan([(5, False)], 5) == [] and eviction.plan([(6, False)], 5) == [0]
    assert eviction.plan([(5, True), (5, True)], 0) == []  # protected entries stay even over budget
    assert eviction.plan([], 0) == []
    assert eviction.plan([(3, False), (4, False)], 0) == [0, 1]
    assert eviction.plan([(0, False), (0, False)], 0) == []
    assert eviction.EXPECTED_SECONDS == 600  # ten minutes, as the cache promises


def test_grants_edges():
    from av_driver.rules import grants

    table = [("a", "x", 100), ("b", "y", 50)]
    assert grants.allowed(table, "a", "x", 99) is True and grants.allowed(table, "a", "x", 100) is False
    assert grants.allowed(table, "b", "x", 0) is False and grants.allowed(table, "a", "y", 0) is False
    assert grants.revoke(table, "a") == [("b", "y", 50)]
    assert grants.expire(table, 50) == [("a", "x", 100)] and grants.expire(table, 49) == table


def test_blocks_edges():
    import pytest

    from av_driver.rules import blocks

    assert blocks.layout(10, 4) == [(0, 4), (4, 4), (8, 2)] and blocks.layout(8, 4) == [(0, 4), (4, 4)] and blocks.layout(0, 4) == []
    assert blocks.layout(1, 1 << 20) == [(0, 1)]
    with pytest.raises(ValueError, match="positive"):
        blocks.layout(5, 0)
    with pytest.raises(ValueError, match="positive"):
        blocks.layout(5, -1)
    assert blocks.serve_ok(["a", "b"], 1, "b") and not blocks.serve_ok(["a", "b"], 1, "a")
    assert not blocks.serve_ok(["a", "b"], 2, "b") and not blocks.serve_ok(["a", "b"], -1, "b") and blocks.serve_ok(["a"], 0, "a")
    assert blocks.list_ok("x", "x") and not blocks.list_ok("x", "y")


def test_verifylevel_edges():
    from av_driver.rules import verifylevel as v

    assert (v.STAMP, v.SESSION, v.ALWAYS) == (0, 1, 2)
    assert v.effective(0, 2, 1) == 2 and v.effective(1, 0, 0) == 1 and v.effective(0, 0, 0) == 0
    assert v.must_verify(0, True, True, True) and v.must_verify(2, False, True, True)
    assert not v.must_verify(1, False, True, True) and v.must_verify(1, False, False, True) and v.must_verify(1, False, True, False)
    assert not v.must_verify(0, False, False, True) and v.must_verify(0, False, True, False)
    assert not v.must_verify(1, False, False, False, True) and v.must_verify(1, True, False, False, True)
    assert v.must_verify(2, False, True, True, True)


def test_cacheindex_and_protect_edges():
    from av_driver.rules import cacheindex, protect

    assert cacheindex.rebuild([(1, 64, True), (2, 63, True), (3, 64, False), (4, 64, True)]) == [1, 4]
    assert cacheindex.grants_after_rebuild([("a", 1)]) == [] and not cacheindex.usable(64, True, False) and cacheindex.usable(64, True, True)
    assert not cacheindex.usable(65, True, True) and not cacheindex.usable(64, False, True)
    assert protect.kept(5, [(10, False, 1), (3, False, 2), (10, True, 3), (9, False, 1)]) == [1, 1]
    assert protect.kept(10, [(10, False, 1)]) == [] and protect.kept(9, [(10, False, 1)]) == [1]
    assert protect.active(0, 1, False) and not protect.active(0, 1, True) and not protect.active(1, 1, False)


def test_hotcopy_edges():
    from av_driver.rules import hotcopy

    assert hotcopy.FULL_READS == 2 and hotcopy.wanted(True, 2) and not hotcopy.wanted(True, 1) and not hotcopy.wanted(False, 9)
    assert hotcopy.visible(True, True) and not hotcopy.visible(True, False) and not hotcopy.visible(False, True)
    assert hotcopy.may_remove(1) and not hotcopy.may_remove(0)


def test_readahead_and_mountstate_edges():
    from av_driver.rules import mountstate as m
    from av_driver.rules import readahead

    assert readahead.window(True, False, 3, 4096, 1000) == 1000 and readahead.window(True, False, 3, 400, 1000) == 400
    assert readahead.window(True, False, 1, 4096, 1000) == 0 and readahead.window(True, False, 2, 5, 9) == 5
    assert readahead.window(False, False, 9, 9, 9) == 0 and readahead.window(True, True, 9, 9, 9) == 0
    assert m.run(5, [(m.MOVE, 9), (m.PUSH, 0), (m.FAIL, 0)]) == 5 and m.run(5, [(m.MOVE, 9), (m.REMOUNT, 7), (m.PUSH, 0)]) == 7
    assert m.may_start_read(m.ACTIVE) and not m.may_start_read(m.DRAINING) and not m.may_start_read(m.UNMOUNTED)
    assert m.begin_unmount(m.ACTIVE, True, False) == m.ACTIVE and m.begin_unmount(m.ACTIVE, True, True) == m.DRAINING
    assert m.begin_unmount(m.ACTIVE, False, False) == m.DRAINING and m.begin_unmount(m.DRAINING, False, False) == m.DRAINING
    assert m.finish_unmount(m.DRAINING, 3, False) == (m.DRAINING, 3) and m.finish_unmount(m.DRAINING, 3, True) == (m.UNMOUNTED, 0)
    assert m.finish_unmount(m.DRAINING, 0, False) == (m.UNMOUNTED, 0) and m.finish_unmount(m.ACTIVE, 2, True) == (m.ACTIVE, 2)


def test_overlay_edges():
    from av_driver.rules import overlay as o

    base = {"a": 1, "b": 2}
    view = o.run(base, [(o.WRITE, "c", 3), (o.RENAME, "a", "z"), (o.DELETE, "b", None), (o.RENAME, "ghost", "q"), (o.RENAME, "c", "c")])
    assert view == {"c": 3, "z": 1} and base == {"a": 1, "b": 2}
    assert o.diff(base, view) == {"c": 3, "z": 1, "a": None, "b": None}
    assert o.apply(base, o.diff(base, view)) == view and o.diff(base, base) == {} and o.apply(base, {}) == base
    assert o.apply({"a": 1}, {"a": None, "x": 5}) == {"x": 5} and o.apply({}, {"gone": None}) == {}
    assert o.diff({"a": None}, {"a": None}) == {} and o.diff({}, {"a": None}) == {"a": None}
    assert o.step({"a": 1}, (o.DELETE, "nope", None)) == {"a": 1}
    assert o.gate("t", "t", False) and o.gate("t", "u", True) and not o.gate("t", "u", False) and o.gate(None, None, False)


def test_journal_edges():
    from av_driver.rules import ovjournal as j

    log = [(0, 1), (0, 2), (1, 0), (0, 3)]
    assert j.recover(log) == [1, 2] and j.recover([]) == [] and j.recover([(1, 0), (1, 0)]) == []
    assert j.recover(log + [(1, 0)]) == [1, 2, 3] and j.canon(log) == [(0, 1), (1, 0), (0, 2), (1, 0)]
    assert j.recover(j.canon(log)) == j.recover(log) and j.canon(j.canon(log)) == j.canon(log)
    assert all(j.recover(log[:k]) == j.recover(log)[:len(j.recover(log[:k]))] for k in range(len(log) + 1))


def test_gguf_layout_edges():
    import aether_core

    from av_driver.rules.gguflayout import piece_sizes

    top = 2**64 - 1
    for args, want in (((40, 32, 200, [0]), [64, 136]), ((64, 32, 200, [0]), [64, 136]), ((40, 32, 200, [64, 0]), [64, 64, 72]),
                       ((40, 32, 64, [0]), None), ((40, 32, 65, [0]), [64, 1]), ((40, 32, 200, [128]), [192, 8]), ((40, 32, 200, [160]), None),
                       ((40, 32, 200, [0, 0]), None), ((40, 32, 200, []), None), ((40, 0, 200, [0]), None), ((40, 1, 200, [0]), [40, 160]),
                       ((0, 32, 200, [0]), None), ((0, 32, 200, [32]), [32, 168]), ((300, 32, 200, [0]), None),
                       ((40, 32, 200, [1]), None), ((40, 32, top, [top - 31]), None), ((top - 4, 32, top, [0]), None)):
        assert piece_sizes(*args) == want, args
        assert aether_core.gguf_layout(*args) == want, args


def test_tensor_view_edges():
    from av_driver.rules.tensorview import problem

    assert problem(8, 8, []) is None and problem(9, 8, []) == "bad_range"
    assert problem(8, 16, [(0, 8, 2, 4)]) is None and problem(8, 15, [(0, 8, 2, 4)]) == "bad_range"
    assert problem(0, 8, [(4, 4, 0, 4)]) is None and problem(0, 8, [(5, 4, 0, 0)]) == "bad_range"
    assert problem(0, 8, [(0, 8, 3, 4)]) == "bad_size" and problem(0, 8, [(0, 7, 9, 0)]) is None
    assert problem(0, 9, [(4, 9, 0, 0), (0, 4, 0, 0)]) is None and problem(0, 9, [(3, 9, 0, 0), (0, 4, 0, 0)]) == "overlap"
    assert problem(0, 8, [(0, 4, 0, 0), (4, 4, 0, 0), (4, 8, 0, 0)]) is None


def test_tune_edges():
    from av_driver.rules import tune

    base = (True, True, 100, 0)
    assert tune.choose([]) is None and tune.choose([(False, True, 1, 0), (True, False, 1, 0)]) is None
    assert tune.choose([base, (True, True, 105, 0)]) == 1 and tune.choose([base, (True, True, 104, 0)]) == 0
    assert tune.choose([(True, True, 100, 3), (True, True, 110, 7)]) == 0 and tune.choose([(True, True, 100, 3), (True, True, 111, 7)]) == 1
    assert tune.clamp(50, 16, 0, 32) == 16 and tune.clamp(50, 64, 8, 32) == 8 and tune.clamp(50, 64, 0, 32) == 32
    assert tune.clamp(0, 4, 4, 4) == 1 and tune.clamp(3, 9, 1, 9) == 1
    assert tune.verify_choice(0, 0, 0, False) == 1 and tune.verify_choice(0, 0, 0, True) == 0
    assert tune.verify_choice(2, 1, 0, True) == 2 and tune.verify_choice(0, 1, 2, True) == 2 and tune.verify_choice(0, 2, 0, True) == 2


def test_cpu_plan_edges():
    from av_driver.rules import cpuplan

    assert cpuplan.workers(32, 0, 8, False, False) == (8, 4, 4) and cpuplan.workers(32, 2, 8, False, False) == (2, 1, 2)
    assert cpuplan.workers(32, 1, 8, False, False) == (1, 1, 1) and cpuplan.workers(3, 0, 8, True, False) == (1, 1, 1)
    assert cpuplan.workers(8, 0, 8, False, True) == (4, 2, 4) and cpuplan.workers(0, 0, 0, False, False) == (1, 1, 1)
    two = [[0, 1], [2, 3]]
    assert cpuplan.affinity(two, 0, [0, 1, 2, 3], False) == [0, 1] and cpuplan.affinity(two, 0, [0, 1, 2, 3], True) == [2, 3]
    assert cpuplan.affinity(two, 0, [0, 1], True) == [0, 1] and cpuplan.affinity(two, -1, [3], False) == [3]
    assert cpuplan.affinity([], -1, [5], True) == [5] and cpuplan.affinity([[9]], -1, [1], False) == [1]


def test_history_edges():
    from av_driver.rules import history

    assert history.encode("") == "" and history.decode("100%") == "100%" and history.decode("%4") == "%4"
    assert history.encode("a b") == "a b" and history.encode("lpt9") == "%6Cpt9" and history.encode("lpt10") == "lpt10"
    assert history.encode(chr(127)) == "%7F" and history.encode(chr(31) + "a") == "%1Fa" and history.encode("a.") == "a%2E"
    assert history.folders(["a", "A", "a~1"], True) == ["a~", "A~1", "a%7E1"]


def test_receipt_edges():
    from av_driver.rules import receipt

    assert receipt.add([(2, 4)], 3, 3) == [(2, 4)] and receipt.add([(5, 6)], 1, 2) == [(1, 2), (5, 6)]
    assert receipt.add([(1, 2)], 2, 3) == [(1, 3)] and receipt.add([(1, 2), (4, 5), (8, 9)], 2, 8) == [(1, 9)]
    assert receipt.status([], 0) == "full" and receipt.status([(0, 3)], 4) == "partial"


def test_checkpoint_edges():
    from av_driver.rules import checkpoint as rule

    assert rule.is_ready(0, 3.0, 3.0, False, True) and not rule.is_ready(1, 9, 3, False, True) and not rule.is_ready(0, 2.9, 3, False, True)
    assert not rule.is_ready(0, 9, 3, True, True) and not rule.is_ready(0, 9, 3, False, False)
    for name in (".x", "a~", "A.TMP", "b.temp", "c.partial", "d.part", "e.swp", "f.crdownload"):
        assert rule.is_temporary(name), name
    assert not rule.is_temporary("model.safetensors") and not rule.is_temporary("tmp")
    assert rule.choose({"a": (True, True)}, [["a", "b"]]) == [] and rule.choose({"a": (True, False)}, []) == []


def test_replay_edges():
    from av_driver.rules import replay

    assert replay.predict([], {"a": 1}, 10) == [] and replay.predict([["a"], ["a"]], {"a": 11}, 10) == []
    assert replay.predict([["a", "a"]], {"a": 1}, 10) == [] and replay.predict([["a", "b"], ["b", "a"]], {"a": 5, "b": 5}, 10) == ["b", "a"]
    assert replay.still_useful(0, 0) and replay.still_useful(6, 10) and not replay.still_useful(5, 10)
    assert not replay.still_useful(59, 99) and replay.still_useful(60, 99)


def test_restorepoint_edges():
    from av_driver.rules import restorepoint as rule

    assert rule.bucket(0) == 0 and rule.bucket(3599) == 0 and rule.bucket(3600) == 1 and rule.bucket(86399) == 23
    assert rule.bucket(86400) == 25 and rule.bucket(172800) == 26
    ages = list(range(40))
    assert rule.kept(ages, [0] * 40) == list(range(6))
    many = [n * 3600 for n in range(40)]
    assert rule.kept(many, [0] * 40) == list(range(24))
    assert rule.kept([0, 1], [1, 1], budget=2) == [0, 1] and rule.kept([0], [1], max_points=0) == []
    assert rule.kept(list(range(8)), [0] * 7 + [0]) == [0, 1, 2, 3, 4, 5]
    assert rule.kept([0, 1], [1, (10 << 30) - 1]) == [0, 1] and rule.kept([0, 1], [1, 10 << 30]) == [0]


def test_safemode_edges():
    from av_driver.rules import safemode as rule

    assert rule.crash((False, (0, 1)), 599) == (True, (0, 1, 599)) and rule.crash((False, (0, 1)), 600) == (False, (1, 600))
    assert rule.crash(rule.CLEAR, 5) == (False, (5,)) and rule.leave((True, (1,))) == (False, ())
    assert all(not rule.allowed(part, True) and rule.allowed(part, False) for part in rule.OPTIONAL) and rule.allowed("read", True)
    assert rule.watch(True, 7, 1) == "wait" and rule.watch(True, 8, 1) == "release" and rule.watch(False, 0, 0) == "end"


def test_repair_edges():
    from av_driver.rules import repair as rule

    assert rule.due(rule.EVERY, 0, True, True, False) and not rule.due(rule.EVERY - 1, 0, True, True, False)
    assert not rule.due(10**9, 0, False, True, False) and not rule.due(10**9, 0, True, False, False) and not rule.due(10**9, 0, True, True, True)
    seen: list[int] = []
    assert rule.first_sound(seen.append(n) or n == 1 for n in range(5)) == 1 and seen == [0, 1]
    assert rule.first_sound([]) == -1 and rule.verdict(False, 0) == "repaired" and rule.verdict(False, -1) == "lost" and rule.verdict(True, -1) == "keep"


def test_ring_edges():
    from av_driver.rules import ring as rule

    state, first = rule.submit(rule.new(1), 0)
    assert first == 0 and rule.submit(state, 1) == (state, -1)
    assert rule.complete(state, 7) == state and rule.complete(state, 0) == rule.new(1)
    assert rule.submit(rule.new(0), 0) == (rule.new(0), -1)
    two = rule.submit(rule.submit(rule.new(2), 5)[0], 6)[0]
    assert rule.complete(two, 1) == ((1,), ((0, 5),))
    assert rule.deliver([2, 1], 0) == ([], 0) and rule.deliver([2, 0, 1], 0) == ([0, 1, 2], 3)


def test_gpubatch_edges():
    from av_driver.rules import gpubatch as rule

    assert rule.pack([], 64) == [] and rule.pack([0, 0], 64) == []
    assert rule.pack([64], 64) == [[(0, 0, 64)]] and rule.pack([1, 64, 1], 64) == [[(0, 0, 1)], [(1, 0, 64)], [(2, 0, 1)]]
    assert rule.pack([1, 1], 64) == [[(0, 0, 1), (1, 16, 1)]] and rule.pack([48, 16], 64) == [[(0, 0, 48), (1, 48, 16)]]
    assert rule.pack([48, 17], 64) == [[(0, 0, 48)], [(1, 0, 17)]] and rule.pack([3, 3], 64, 1) == [[(0, 0, 3), (1, 3, 3)]]


def test_swap_edges():
    from av_driver.rules import swap as rule

    old, new = {"a": "1", "b": "2", "gone": "3"}, {"a": "1", "b": "9", "c": "4"}
    assert rule.plan(old, new) == (["b", "c"], ["b", "gone"])
    assert rule.outcome(old, new, {"b", "c"}, True) == (new, True)
    assert rule.outcome(old, new, {"b"}, False) == (old, True)
    assert rule.outcome(old, new, {"c"}, True) == ({"a": "1", "c": "4"}, False)


def test_save_edges():
    from av_driver.rules import save as rule

    state = rule.step(rule.step(rule.step(rule.NEW, "save"), "write"), "copied")
    assert state == (rule.WRITING, 1, 1, 0) and rule.step(state, "save") == state
    state = rule.step(rule.step(state, "write"), "committed")
    assert state == (rule.SAVED, 2, 1, 1) and rule.step(state, "save")[0] == rule.COPYING
    assert rule.step(rule.step(rule.NEW, "save"), "error")[0] == rule.FAILED and rule.step(rule.NEW, "error") == rule.NEW
    assert [rule.decide(False, "skip"), rule.decide(True, "skip"), rule.decide(True, "wait")] == ["start", "skip", "wait"]


def test_share_edges():
    from av_driver.rules import share as rule

    one, joined = rule.join(rule.NEW, 1)
    assert joined and rule.leave(one, 2) == one and rule.leave(one, 1) == (frozenset(), True)
    assert rule.join(rule.leave(one, 1), 3) == ((frozenset(), True), False)
    assert rule.reap(rule.NEW, set()) == rule.NEW and rule.reap(one, set()) == (frozenset(), True)
    two = rule.join(one, 2)[0]
    assert rule.reap(two, {2, 5}) == (frozenset({2}), False)


def test_layout_edges():
    from av_driver.rules import layouts as rule

    assert rule.place("huggingface", "sub/a.json", "org--m", "c1") == "hub/models--org--m/snapshots/c1/sub/a.json"
    assert rule.place("comfyui", "loras/x.safetensors", "r", "c") == "models/loras/x.safetensors"
    assert rule.place("comfyui", "models/vae/v.pt", "r", "c") == "models/vae/v.pt"
    assert rule.place("comfyui", "weights/Big.SafeTensors", "r", "c") == "models/checkpoints/weights/Big.SafeTensors"
    assert rule.place("comfyui", "loras", "r", "c") == "" and rule.place("comfyui", "readme.md", "r", "c") == ""
    assert rule.place("comfyui", "models", "r", "c") == ""
    assert rule.arrange("comfyui", ["vae/a.pt", "models/vae/a.pt"], "r", "c") == ([], "two files would appear at 'models/vae/a.pt'")
    assert rule.arrange("huggingface", ["../x"], "r", "c")[0] == [] and rule.arrange("comfyui", ["a.md"], "r", "c") == ([], "")
    assert not rule.safe("a//b") and not rule.safe("a\\b") and rule.safe("a/b")


def test_url_edges():
    from av_driver.rules import urls

    digest = "a" * 64
    address = urls.Address(remote="origin", project="team/llama", ref="feature/x", path=("w.safetensors",), tensor="a#b")
    assert urls.render(address) == "av://origin/team%2Fllama@feature%2Fx/w.safetensors#tensor=a%23b"
    assert urls.parse(urls.render(address)) == address and urls.valid(address)
    assert urls.parse("av://p@main") == urls.Address(project="p", ref="main")
    assert urls.parse(f"av://@sha256:{digest}#tensor=t") == urls.Address(digest=digest, tensor="t")
    for bad in ("p@main", "av://p", "av://p@", "av://@main", "av://p@main/", "av://p@main//a", "av://p@main/..", "av://p@main/%2F",
                "av://u:pw@host/p@main", "av://host:80/p@main", "av://a/b/c@main", "av:///p@main", "av://p@main#x", "av://p@main#tensor=",
                "av://p@main#tensor=%", "av://p@main/a?b", "av://p@main/%41", "av://p@main/a%2", "av://p@ma\nin", "av://p@main/a\\b",
                f"av://@sha256:{digest[:-1]}", f"av://@sha256:{digest.upper()}", f"av://@sha256:{digest}/a"):
        assert urls.parse(bad) is None, bad
    assert urls.name(" ") and urls.name("~") and not urls.name("\x1f") and not urls.name("\x7f")
    with pytest.raises(AttributeError):
        address.ref = "other"  # type: ignore[misc]
    assert not urls.valid(urls.Address(project="p", ref="m", tensor="\x01"))
    assert not urls.valid(urls.Address(digest=digest, project="p")) and not urls.valid(urls.Address(digest="x"))
    assert not urls.valid(urls.Address(project="p", ref="m", path=("a/b",)))
    assert urls.pinned(urls.Address(digest=digest)) and urls.pinned(urls.Address(project="p", ref=digest))
    assert not urls.pinned(urls.Address(project="p", ref="main"))
    assert urls.answer(True, True) == "found"
    assert urls.answer(False, True) == urls.answer(False, False) == urls.answer(True, False) == "not_found"


def test_guarantee_edges():
    from av_driver.rules import guarantee as rule

    assert rule.MODES == ("on-demand", "strict", "offline", "complete") and rule.LEVELS == ("stamp", "session", "always")
    assert rule.ready("complete", [], []) and not rule.ready("complete", ["a"], []) and rule.ready("strict", ["a"], [])
    assert rule.missing([("x", []), ("y", ["a", "b"])], ["a"]) == ["y"] and rule.missing([], []) == []


def test_difftree_edges():
    from av_driver.rules import difftree as rule

    assert rule.split_range("a..b") == ("a", "b", False) and rule.split_range("v1...v2") == ("v1", "v2", True)
    assert rule.split_range("HEAD~1..team/x.y") == ("HEAD~1", "team/x.y", False)
    for bad in ("a", "..b", "a..", "...b", "a...", "a....b", "a..b..c", ""):
        assert rule.split_range(bad) is None, bad
    assert rule.renames({"a": "1", "b": "1"}, {"c": "1"}, ["c"], ["a", "b"]) == [("a", "c")]


def test_provenance_edges():
    from av_driver.rules import provenance as rule

    assert rule.all_verified([], []) and not rule.all_verified(["a"], [])
    assert rule.piece_state(0, "a", iter([(0, "a", False), (0, "a", True)])) == "verified"
    assert rule.piece_state(1, "a", [(0, "a", True)]) == "not read yet"


def test_hint_edges():
    from av_driver.rules import hints as rule

    assert rule.PATTERNS == ("sequential", "shard", "random")
    assert rule.ahead("sequential", [1, 1], -3, 0, 2) == [0, 1] and rule.ahead(None, [1, 1], 0, 1, 2) == [0]


def test_agent_edges():
    from av_driver.rules import agents as rule

    assert rule.MODES == {"read-only": 0, "overlay": 1, "commit": 2}
    assert rule.decide(True, True, rule.READ, [(True, None)]) and not rule.decide(True, True, rule.OVERLAY, [(True, None)])
    assert rule.decide(True, False, rule.READ, [(True, 2), (False, 1)])
    assert not rule.decide(True, False, rule.OVERLAY, [(True, 2), (False, 1)])


def test_archive_edges():
    from av_driver.rules import archive as rule

    assert (rule.MEMBERS, rule.RATIO) == (100_000, 1000)
    assert rule.problem([], 0) is None and "outside" in rule.problem([(-1, 1, 1)], 5) and "outside" in rule.problem([(0, -1, 0)], 5)
    assert "share" in rule.problem([(0, 3, 3), (2, 1, 1)], 5) and "implausibly" in rule.problem([(0, 1, 1001)], 5)
    assert "more than 1" in rule.problem([(0, 1, 1), (1, 1, 1)], 5, members=1)
    assert rule.problem([(0, 2, 2), (2, 3, 3)], 5) is None
    assert rule.safe_name(["a", "b.txt"]) and not rule.safe_name([])
    for bad in ([""], ["."], [".."], ["a/b"], ["a\\b"], ["c:"], ["a\0"]):
        assert not rule.safe_name(bad), bad


def test_seal_edges():
    from av_driver.rules import seal

    one = [(1, 1)]
    assert seal.runnable(True, False, 1, 2, one, one) and not seal.runnable(True, False, 2, 2, one, one)
    assert not seal.runnable(False, False, 1, 2, one, one) and not seal.runnable(True, True, 1, 2, one, one)
    assert not seal.runnable(True, False, 1, 2, one, [(1, 1), (2, 2)]) and not seal.runnable(True, False, 1, 2, [(1, 1), (2, 2)], one)
    assert seal.within([], one) and not seal.within(one, [])


def test_workload_edges():
    from av_server import workload_rules as rules

    assert (rules.OTHER, rules.REF, rules.COMMIT, rules.OBJECT, rules.INFO) == (0, 1, 2, 3, 4) and rules.LEEWAY_S == 30
    assert rules.may_exchange(True, True, True, True, 39, 10) and not rules.may_exchange(True, True, True, True, 40, 10)
    for index in range(4):
        flags = [True] * 4
        flags[index] = False
        assert not rules.may_exchange(*flags, 0, 10)
    assert rules.may_request(True, rules.INFO, False, False, False) and not rules.may_request(False, rules.INFO, True, True, True)
    assert rules.may_request(True, rules.REF, True, False, False) and not rules.may_request(True, rules.COMMIT, False, True, True)
    assert rules.may_request(True, rules.OBJECT, False, True, True) and not rules.may_request(True, rules.OBJECT, True, True, False)
    assert not rules.may_request(True, rules.OBJECT, True, False, True) and not rules.may_request(True, rules.OTHER, True, True, True)


def test_policy_edges():
    from av_driver.rules import policy

    assert policy.MODES == ("read-only", "overlay", "commit", "writeback")
    assert policy.limit(None, None) is None and policy.limit(5, None) == 5 and policy.limit(None, 5) == 5
    assert policy.limit(5, 3) == 3 and policy.limit(3, 5) == 3
    assert policy.allows(None, 1, False, False) and not policy.allows([0], 1, False, True) and not policy.allows(None, 0, True, False)
    assert policy.allows([1], 1, True, True)


def test_pairing_edges():
    from av_driver.rules import pairing

    assert pairing.usable(1, 2, False) and not pairing.usable(2, 2, False) and not pairing.usable(1, 2, True)


def test_peer_edges():
    from av_driver.rules import peer

    assert peer.may_answer(True, False, True, True) and not peer.may_answer(True, True, True, True)
    assert peer.may_listen(True, False, False) and peer.may_listen(False, True, False)
    assert not peer.may_listen(False, False, False) and not peer.may_listen(True, True, True)


def test_fabric_edges():
    from av_driver.rules import fabric

    assert fabric.owners({"b": 1, "a": 1, "c": 2}, 2) == ["c", "a"] and fabric.owners({"a": 1}, -1) == []
    assert [fabric.member_state(s) for s in (14, 15, 59, 60)] == ["alive", "suspect", "suspect", "gone"]
    ok = (True, 5, 5, 905, True, True)
    assert fabric.may_serve(*ok) and not fabric.may_serve(True, 905, 5, 905, True, True)
    assert not fabric.may_serve(True, 4, 5, 100, True, True) and not fabric.may_serve(True, 6, 5, 906, True, True)
    assert not fabric.may_serve(False, 5, 5, 900, True, True) and not fabric.may_serve(True, 5, 5, 900, False, True)
    assert not fabric.may_serve(True, 5, 5, 900, True, False)


def test_writeback_edges():
    from av_driver.rules import writeback as w

    assert [w.decide(False, ["a"], ["a"]), w.decide(True, ["a"], ["b"]), w.decide(True, ["a"], ["a"])] == [0, 1, 2]
    assert w.due(5, 5, 0, 10) and w.due(0, 5, 10, 10) and not w.due(4, 5, 9, 10)
    assert w.may_write(0, 99, 1) and w.may_write(1, 9, 10) and not w.may_write(1, 10, 10)
    assert w.advance(w.LOCAL, w.COMMIT) == w.COMMITTED and w.advance(w.LOCAL, w.SENT) == w.LOCAL
    assert w.advance(w.COMMITTED, w.SENT) == w.UPLOADED and w.advance(w.UPLOADED, w.COMMIT) == w.UPLOADED
    assert w.advance(w.UPLOADED, w.WRITE) == w.LOCAL


def test_lake_edges():
    from av_driver.rules import lake

    assert lake.may_serve("1", "1") and not lake.may_serve("1", "2")
    assert lake.may_upload(None, None) and not lake.may_upload(None, "1") and not lake.may_upload("1", None)
    assert lake.record_holds(None, "x") and lake.record_holds("x", "x") and not lake.record_holds("x", "y")
    assert lake.conflict_name("a/b.tar", "S") == "a/b.conflict-S.tar"
    assert lake.conflict_name(".env", "S") == ".env.conflict-S" and lake.conflict_name("d/noext", "S") == "d/noext.conflict-S"


def test_kernel_path_edges():
    from av_driver.rules import kernelpath

    assert kernelpath.offer(True, True, True, False) and not kernelpath.offer(True, True, True, True)
    assert not kernelpath.offer(False, True, True, False) and not kernelpath.offer(True, False, True, False)
    assert not kernelpath.offer(True, True, False, False)
    assert kernelpath.path_accepted(["a" * 255]) and not kernelpath.path_accepted(["a" * 256])
    assert kernelpath.path_accepted(["a" * 255] * 16) and not kernelpath.path_accepted(["a" * 255] * 16 + ["b"])
    assert kernelpath.path_accepted(["a" * 255] * 15 + ["a" * 254, "b"]) is False
    assert not kernelpath.path_accepted([]) and not kernelpath.path_accepted(["a\0b"]) and not kernelpath.path_accepted(["a/b"])
    assert kernelpath.read_length(10, 0, 4) == 4 and kernelpath.read_length(10, 8, 4) == 2
    assert kernelpath.read_length(10, 10, 4) == 0 and kernelpath.read_length(10, -1, 4) == 0 and kernelpath.read_length(10, 0, 0) == 0


def test_lazy_block_edges():
    from av_driver.rules import lazyblocks

    assert list(lazyblocks.touched(3, 0, 4)) == [] and list(lazyblocks.touched(3, 2, 4)) == [0, 1]
    assert list(lazyblocks.touched(4, 4, 4)) == [1]
    assert lazyblocks.to_fill(0, 4, 4, 10, set()) == [] and lazyblocks.to_fill(8, 2, 4, 10, set()) == []
    assert lazyblocks.to_fill(8, 1, 4, 10, set()) == [2] and lazyblocks.to_fill(8, 1, 4, 8, set()) == []
    assert lazyblocks.to_fill(1, 1, 4, 10, {0}) == []
    assert lazyblocks.segments(0, 12, 4, 6, set()) == [(True, 0, 6), (False, 6, 6)]
    assert lazyblocks.segments(0, 8, 4, 100, {1}) == [(True, 0, 4), (False, 4, 4)]
    assert lazyblocks.segments(0, 0, 4, 100, set()) == []
    assert lazyblocks.shortened(10, 3) == 3 and lazyblocks.shortened(3, 10) == 3


def test_quiet_edges():
    from av_engine import quiet_rules as q

    assert q.effective("on", 0, 10**9) == "on" and q.effective("on", 10, 9) == "on" and q.effective("on", 10, 10) == "auto"
    assert q.effective("off", 10, 11) == "off"
    assert not q.quiet("off", 0, 5, True, 5) and q.quiet("on", 0, 5, False, 0)
    assert q.quiet("auto", 0, 5, True, 0) and not q.quiet("auto", 0, 5, False, 0)
    assert q.quiet("auto", 0, 60, False, 1) and not q.quiet("auto", 0, 61, False, 1) and not q.quiet("auto", 0, 1, False, 0)
    assert q.seen(True, 7, 3) == 7 and q.seen(False, 7, 3) == 3
    assert q.limits(True, 5, 6, 300, 0) == (0, 0, 0) and q.limits(True, 5, 6, 300, 1) == (0, 0, 300)
    assert q.limits(False, 5, 6, 300, 0) == (5, 6, 300)


def test_refresh_edges():
    from av_driver.rules import refresh

    assert refresh.to_fetch(["a"], ["b", "a", "b", "c"]) == ["b", "c"]
    assert refresh.to_fetch([], []) == [] and refresh.to_fetch(["a"], ["a", "a"]) == []


def test_an_arming_of_the_compiled_read_path_is_over_exactly_at_its_time():
    from av_driver.rules import fastpath

    assert fastpath.expired(fastpath.SECONDS) and not fastpath.expired(fastpath.SECONDS - 0.001)


def test_a_download_that_finishes_leaves_the_running_ones():
    from av_driver.rules import trace

    assert trace.progress_step(2, 100, [5], [7, 9], "finish", 0) == ([5], [9])
    assert trace.progress_step(2, 100, [5], [7], "finish", 3) is None
