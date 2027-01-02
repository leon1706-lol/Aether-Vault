"""AV Driver's pure rules against their Lean models: every generated case runs through the Python rule."""
from __future__ import annotations

import pytest

from av_areas.system.service.formal import load_cases


def test_read_plan_matches_the_lean_model():
    from av_driver.rules.readplan import plan_read

    cases = load_cases("driver_read_plan")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g = case["input"]
        got = [list(e) for e in plan_read(g["sizes"], g["offset"], g["length"])]
        assert got == case["expected"]["plan"], (index, g)
    assert any(c["expected"]["plan"] for c in cases) and any(not c["expected"]["plan"] for c in cases)


def test_snapshot_cover_matches_the_lean_model():
    from av_sdk.storage import cover_problem

    cases = load_cases("driver_snapshot")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g = case["input"]
        assert cover_problem(g["size"], [tuple(s) for s in g["spans"]]) == case["expected"]["problem"], (index, g)
    seen = {c["expected"]["problem"] for c in cases}
    assert seen == {None, "piece_gap", "piece_sum"}


def test_serve_matches_the_lean_model():
    from av_driver.rules import hydration

    cases = load_cases("driver_serve")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g = case["input"]
        state = hydration.run(g["key"], [tuple(e) for e in g["events"]])
        want = case["expected"]
        assert (state[0], state[1], hydration.can_serve(state)) == (want["phase"], want["content"], want["serve"]), (index, g)
    assert {c["expected"]["phase"] for c in cases} == {"missing", "fetching", "checking", "ready", "failed"}
    assert any(c["expected"]["serve"] for c in cases) and any(not c["expected"]["serve"] for c in cases)


def test_paths_match_the_lean_model():
    from av_driver.rules import names

    cases = load_cases("driver_paths")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        tree = [tuple(p) for p in g["tree"]]
        found = names.lookup(tree, g["request"])
        assert (list(found) if found is not None else None) == want["found"], (index, g)
        assert names.good_path(g["request"]) == want["good"], (index, g)
        pairs = names.case_collisions(str.lower, tree)
        assert [[list(a), list(b)] for a, b in pairs] == want["collisions"], (index, g)
    assert any(c["expected"]["found"] for c in cases) and any(c["expected"]["collisions"] for c in cases)
    assert any(not c["expected"]["good"] for c in cases)


def test_lifecycle_matches_the_lean_model():
    from av_driver.rules import lifecycle

    cases = load_cases("driver_lifecycle")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        phase, running, off = lifecycle.run(case["input"]["events"])
        want = case["expected"]
        assert (phase, running, off) == (want["phase"], want["running"], want["off"]), (index, case["input"])
    assert any(c["expected"]["running"] for c in cases) and any(c["expected"]["off"] for c in cases)
    assert {c["expected"]["phase"] for c in cases} == {"not_installed", "inactive", "active"}


def test_ipc_auth_matches_the_lean_model():
    from av_driver.rules import ipcauth

    cases = load_cases("driver_ipc_auth")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        seen: list = []
        verdicts = []
        for r in g["requests"]:
            verdict, seen = ipcauth.decide(g["window"], g["cap"], seen, r["nonce"], r["ts"], r["now"], r["mac_ok"])
            verdicts.append(verdict)
        assert verdicts == want["verdicts"], (index, g)
        assert [list(e) for e in seen] == want["seen"], (index, g)
    flat = {v for c in cases for v in c["expected"]["verdicts"]}
    assert flat == {"accept", "bad_mac", "stale", "replay", "busy"}


def test_config_matches_the_lean_model():
    from av_driver.rules import config

    cases = load_cases("driver_config")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        table = {k: (lo, hi) for k, lo, hi in g["table"]}
        entries = [(k, v) for k, v in g["entries"]]
        assert [config.entry_ok(table, k, v) for k, v in entries] == want["each"], (index, g)
        assert config.all_ok(table, entries) == want["all"], (index, g)
    flat = [x for c in cases for x in c["expected"]["each"]]
    assert True in flat and False in flat


def test_capability_matches_the_lean_model():
    from av_driver.rules import capability

    cases = load_cases("driver_capability")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        assert capability.effective(g["layers"]) == want["effective"], (index, g)
        got = capability.negotiate(tuple(g["a"]), tuple(g["b"]))
        assert (list(got) if got else None) == want["negotiated"], (index, g)
        assert capability.negotiate(tuple(g["b"]), tuple(g["a"])) == got
    assert any(c["expected"]["negotiated"] is None for c in cases) and any(c["expected"]["negotiated"] for c in cases)


def test_connections_match_the_lean_model():
    from av_driver.rules import connections

    cases = load_cases("driver_connections")["cases"]
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        assert [list(r) for r in connections.ranges(g["size"], g["piece"])] == want["ranges"], (index, g)
        assert connections.start(g["ceiling"]) == want["start"], (index, g)
        got = connections.after(g["count"], g["ceiling"], g["before"], g["rate"], g["failed"])
        assert got == want["after"], (index, g)
    assert any(c["expected"]["ranges"] for c in cases) and any(c["input"]["failed"] for c in cases)


def test_retry_matches_the_lean_model():
    from av_driver.rules import retry

    cases = load_cases("driver_retry")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        assert retry.schedule(g["attempts"], g["base"], g["cap"], g["total"]) == want["schedule"], (index, g)
        assert retry.retryable(g["status"]) is want["retryable"], (index, g)
    assert any(c["expected"]["schedule"] for c in cases) and any(not c["expected"]["retryable"] for c in cases)


def test_bandwidth_matches_the_lean_model():
    from av_driver.rules import bandwidth

    cases = load_cases("driver_bandwidth")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        tokens, granted = bandwidth.run(g["burst"], g["rate"], g["tokens"], [tuple(e) for e in g["events"]])
        assert (tokens, granted) == (want["tokens"], want["granted"]), (index, g)
    assert any(c["expected"]["granted"] for c in cases)


def test_admission_matches_the_lean_model():
    from av_driver.rules import admission

    cases = load_cases("driver_admission")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        assert admission.admit(g["workers"], g["limit"], g["running"], g["inflight"], g["size"]) is want["start"], (index, g)
        assert admission.pick(g["classes"]) == want["pick"], (index, g)
    assert any(c["expected"]["start"] for c in cases) and any(not c["expected"]["start"] for c in cases)
    assert any(c["expected"]["pick"] is None for c in cases) and any(c["expected"]["pick"] for c in cases)


def test_coalesce_matches_the_lean_model():
    from av_driver.rules import coalesce

    cases = load_cases("driver_coalesce")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        want = case["expected"]
        state, effects = coalesce.run(coalesce.INIT, case["input"]["events"])
        assert state == (want["waiters"], want["running"]) and effects == want["effects"], (index, case["input"])
    flat = {e for c in cases for e in c["expected"]["effects"]}
    assert flat == {"none", "start", "cancel", "deliver"}


def test_eviction_matches_the_lean_model():
    from av_driver.rules import eviction

    cases = load_cases("driver_evict")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g = case["input"]
        entries = [(size, prot) for size, prot in g["entries"]]
        assert eviction.plan(entries, g["target"]) == case["expected"]["dropped"], (index, g)
    assert any(c["expected"]["dropped"] for c in cases) and any(not c["expected"]["dropped"] for c in cases)


def test_the_two_segments_match_the_lean_model():
    from av_driver.rules import eviction

    cases = load_cases("driver_segments")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g = case["input"]
        assert eviction.stay(g["sizes"], g["budget"]) == case["expected"]["stay"], (index, g)
    assert {case["expected"]["stay"] < len(case["input"]["sizes"]) for case in cases} == {True, False}


def test_the_drop_order_matches_the_lean_model():
    from av_driver.rules import eviction

    cases = load_cases("driver_droporder")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        first, second = (eviction.order_key(*key) for key in case["input"]["pair"])
        assert (first < second) == case["expected"]["before"], (index, case["input"])


def test_grants_match_the_lean_model():
    from av_driver.rules import grants

    cases = load_cases("driver_grants")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        table = [tuple(x) for x in g["grants"]]
        assert grants.allowed(table, g["scope"], g["digest"], g["now"]) is want["allowed"], (index, g)
        assert grants.revoke(table, g["scope"]) == [tuple(x) for x in want["revoked"]], (index, g)
        assert grants.expire(table, g["now"]) == [tuple(x) for x in want["expired"]], (index, g)
    assert any(c["expected"]["allowed"] for c in cases) and any(not c["expected"]["allowed"] for c in cases)


def test_blocks_match_the_lean_model():
    from av_driver.rules import blocks

    cases = load_cases("driver_blocks")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        assert [list(p) for p in blocks.layout(g["size"], g["block"])] == want["layout"], (index, g)
        assert blocks.serve_ok([str(h) for h in g["hashes"]], g["index"], str(g["digest"])) is want["serve"], (index, g)
        assert blocks.list_ok(str(g["expected"]), str(g["actual"])) is want["list"], (index, g)
    assert any(c["expected"]["serve"] for c in cases) and any(not c["expected"]["serve"] for c in cases)


def test_verifylevel_matches_the_lean_model():
    from av_driver.rules import verifylevel

    cases = load_cases("driver_verifylevel")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        assert verifylevel.effective(g["user"], g["company"], g["mount"]) == want["effective"], (index, g)
        assert verifylevel.must_verify(g["level"], g["first"], g["checked"], g["stamp"], g["sealed"]) is want["verify"], (index, g)


def test_cacheindex_and_protect_match_the_lean_model():
    from av_driver.rules import cacheindex, protect

    cases = load_cases("driver_indexrebuild")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        assert cacheindex.rebuild([tuple(f) for f in g["files"]]) == want["rebuild"], (index, g)
        assert cacheindex.usable(g["len"], g["is_file"], g["intact"]) is want["usable"], (index, g)
    cases = load_cases("driver_jobexpiry")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g = case["input"]
        assert protect.kept(g["now"], [tuple(h) for h in g["holds"]]) == case["expected"]["kept"], (index, g)


def test_concurrent_steps_match_the_lean_model():
    from av_driver.rules import trace

    cases = load_cases("driver_concurrent")["cases"]
    assert len(cases) >= 2000
    leased = 0
    for index, case in enumerate(cases):
        slots, mounted = {0: trace.EMPTY_SLOT, 1: trace.EMPTY_SLOT}, True
        for op in case["input"]["ops"]:
            if op[0] == "unmount":
                mounted = False
                continue
            event = tuple(op[2]) if op[0] == "net" else ()
            slots[op[1]] = trace.slot_step(op[1], slots[op[1]], mounted, op[0], event)
            leased += op[0] == "acquire" and slots[op[1]][1] > 0
        got = [[serve[0], serve[1], leases] for serve, leases in (slots[0], slots[1])]
        assert (got, mounted) == (case["expected"]["slots"], case["expected"]["mounted"]), (index, case["input"])
    assert leased > 100  # the cases really reach the state the theorems speak of


def test_progress_steps_match_the_lean_model():
    from av_driver.rules import trace

    cases = load_cases("driver_progress")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g = case["input"]
        waiting, running = list(g["waiting"]), []
        for name, at, taken in g["ops"]:
            after = trace.progress_step(g["workers"], g["limit"], waiting, running, name, at)
            assert (after is not None) is taken, (index, g)
            waiting, running = after or (waiting, running)
        assert (waiting, running) == (case["expected"]["waiting"], case["expected"]["running"]), (index, g)


def test_crash_steps_match_the_lean_model():
    from av_driver.rules import trace

    cases = load_cases("driver_crash")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        repo = ([], [], [], [])
        for name, value in case["input"]["ops"]:
            repo = trace.crash_step(repo, name, value)
        want = case["expected"]
        assert repo == (want["objects"], want["tip"], want["checked"], want["parts"]), (index, case["input"])


def test_mount_index_search_matches_the_lean_model():
    from av_driver.rules import mountindex

    cases = load_cases("driver_mountindex")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        found = mountindex.search(g["names"].__getitem__, g["wanted"], g["low"], g["high"])
        assert found == want["found"], (index, g)
        assert mountindex.inside(g["at"], g["length"], g["size"]) is want["inside"], (index, g)
        assert mountindex.children_inside(g["first"], g["count"], g["total"]) is want["children"], (index, g)
    assert any(c["expected"]["found"] is not None for c in cases)


def test_leftovers_match_the_lean_model():
    from av_driver.rules import leftovers

    cases = load_cases("driver_sweep")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g = case["input"]
        got = leftovers.remove(g["temporary"], g["indexed"], g["alive"], g["age"], g["min_age"])
        assert got is case["expected"]["remove"], (index, g)


def test_hotcopy_matches_the_lean_model():
    from av_driver.rules import hotcopy

    cases = load_cases("driver_hotcopy")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        assert hotcopy.wanted(g["performance"], g["reads"]) is want["wanted"], (index, g)
        assert hotcopy.visible(g["verified"], g["same"]) is want["visible"], (index, g)
        assert hotcopy.may_remove(g["others"]) is want["remove"], (index, g)


def test_readahead_pinned_unmount_match_the_lean_model():
    from av_driver.rules import mountstate, readahead

    cases = load_cases("driver_readahead")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g = case["input"]
        assert readahead.window(g["enabled"], g["pressure"], g["reads"], g["bytes"], g["budget"]) == case["expected"], (index, g)
    cases = load_cases("driver_pinned")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g = case["input"]
        assert mountstate.run(g["commit"], [tuple(e) for e in g["events"]]) == case["expected"], (index, g)
    cases = load_cases("driver_unmount")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        assert mountstate.may_start_read(g["state"]) is want["read"], (index, g)
        assert mountstate.begin_unmount(g["state"], g["dirty"], g["discard"]) == want["begin"], (index, g)
        assert list(mountstate.finish_unmount(g["state"], g["running"], g["deadline"])) == want["finish"], (index, g)


def test_the_compiled_unmount_rules_match_the_lean_model():
    core = pytest.importorskip("av_driver._core", reason="the compiled core was not built here")
    cases = load_cases("driver_unmount")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        assert core.may_start_read(g["state"]) is want["read"], (index, g)
        assert core.begin_unmount(g["state"], g["dirty"], g["discard"]) == want["begin"], (index, g)
        assert list(core.finish_unmount(g["state"], g["running"], g["deadline"])) == want["finish"], (index, g)


def test_overlay_matches_the_lean_model():
    from av_driver.rules import overlay

    cases = load_cases("driver_overlay")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        names = [f"p{i}" for i in range(len(g["base"]))]
        base = {n: c for n, c in zip(names, g["base"]) if c is not None}
        ops = [(k, names[i], names[j] if k == overlay.RENAME else j) for k, i, j in g["ops"]]
        view = overlay.run(base, ops)
        assert view == {n: c for n, c in zip(names, want["view"]) if c is not None}, (index, g)
        expected_diff = {n: (None if c == [None] else c[0]) for n, c in zip(names, want["diff"]) if c is not None}
        assert overlay.diff(base, view) == expected_diff, (index, g)
        assert overlay.apply(base, expected_diff) == view, (index, g)
        assert overlay.gate(str(g["tip"]), str(g["current"]), g["is_new"]) is want["gate"], (index, g)


def test_journal_matches_the_lean_model():
    from av_driver.rules import ovjournal

    cases = load_cases("driver_journal")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        log = [tuple(r) for r in case["input"]["log"]]
        assert ovjournal.recover(log) == case["expected"]["recover"], (index, log)
        assert [list(r) for r in ovjournal.canon(log)] == case["expected"]["canon"], (index, log)


def test_gguf_layout_matches_the_lean_model_in_python_and_cpp():
    import aether_core

    from av_driver.rules.gguflayout import piece_sizes

    cases = load_cases("gguf_layout")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g = case["input"]
        args = (g["header_end"], g["alignment"], g["total"], g["offsets"])
        assert piece_sizes(*args) == case["expected"], (index, g)
        assert aether_core.gguf_layout(*args) == case["expected"], (index, g)
    assert any(c["expected"] for c in cases) and any(c["expected"] is None for c in cases)


def test_tensor_view_matches_the_lean_model():
    from av_driver.rules.tensorview import problem

    cases = load_cases("driver_tensor_view")["cases"]
    assert len(cases) >= 2000
    codes = {None: None, "bad_range": 1, "bad_size": 2, "overlap": 3}
    for index, case in enumerate(cases):
        g = case["input"]
        assert codes[problem(g["start"], g["total"], [tuple(t) for t in g["tensors"]])] == case["expected"], (index, g)
    assert {c["expected"] for c in cases} == {None, 1, 2, 3}


def test_tune_matches_the_lean_model():
    from av_driver.rules import tune

    cases = load_cases("driver_tune")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        rows = [tuple(row) for row in g["rows"]]
        chosen = tune.choose(rows)
        assert (None if chosen is None else list(rows[chosen][2:])) == want["chosen"], (index, g)
        assert tune.clamp(*g["clamp"]) == want["clamp"], (index, g)
        assert tune.verify_choice(*g["verify"]) == want["verify"], (index, g)
    assert any(c["expected"]["chosen"] is None for c in cases) and any(c["expected"]["chosen"] for c in cases)


def test_cpu_plan_matches_the_lean_model():
    from av_driver.rules import cpuplan

    cases = load_cases("driver_cpu_plan")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        assert list(cpuplan.workers(*g["workers"])) == want["workers"], (index, g)
        assert cpuplan.affinity(g["groups"], g["big"], g["allowed"], g["on_big"]) == want["affinity"], (index, g)
        assert cpuplan.classed(want["affinity"], g["efficiency"], g["background"]) == want["classed"], (index, g)


def test_object_codec_matches_the_lean_model_in_python_and_cpp():
    import aether_core

    from av_core import codec as objcodec

    cases = load_cases("object_codec")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        block, stride, grouped = bytes(g["block"]), g["stride"], bytes(want["group"])
        assert objcodec.group(block, stride) == grouped, (index, g)
        assert objcodec.ungroup(grouped, stride) == block, (index, g)
        assert aether_core.ungroup(grouped, stride) == block, (index, g)
        try:
            parsed = list(objcodec.parse_header(bytes(g["header"])))
        except objcodec.CodecError:
            parsed = None
        assert parsed == want["parse"], (index, g)
    assert any(c["expected"]["parse"] for c in cases) and any(c["expected"]["parse"] is None for c in cases)


def test_driver_history_matches_the_lean_model():
    from av_driver.rules import history

    cases = load_cases("driver_history")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        encoded = [history.encode(name) for name in g["names"]]
        assert encoded == want["encoded"], (index, g)
        assert [history.decode(folder) for folder in encoded] == g["names"], (index, g)
        folders = history.folders(g["names"], g["fold_case"])
        assert folders == want["folders"], (index, g)
        seen = [f.casefold() if g["fold_case"] else f for f in folders]
        # the model folds ASCII only; casefold may merge more, never less
        assert len(set(seen)) == len(seen), (index, g)
    assert any("~" in f for c in cases for f in c["expected"]["folders"])


def test_driver_receipt_matches_the_lean_model():
    from av_driver.rules import receipt

    cases = load_cases("driver_receipt")["cases"]
    assert len(cases) >= 2000
    seen = set()
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        ranges: list = []
        for start, end in g["steps"]:
            ranges = receipt.add(ranges, start, end)
        assert [list(r) for r in ranges] == want["ranges"], (index, g)
        assert receipt.status(ranges, g["size"]) == want["status"], (index, g)
        assert receipt.covered(ranges) == len({x for s, e in g["steps"] for x in range(s, e)}), (index, g)
        seen.add(want["status"])
    assert seen == {"full", "partial", "none"}


def test_driver_checkpoint_matches_the_lean_model():
    from av_driver.rules import checkpoint

    cases = load_cases("driver_checkpoint")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        done = {(str(p), v) for p, v in g["done"]}
        files = {str(p): (bool(ready), (str(p), v) not in done) for p, v, ready in g["files"]}
        groups = [[str(p) for p in group] for group in g["groups"]]
        assert checkpoint.choose(files, groups) == sorted(str(p) for p in want["chosen"]), (index, g)
    assert any(c["expected"]["chosen"] for c in cases) and any(c["input"]["groups"] for c in cases)


def test_driver_replay_matches_the_lean_model():
    from av_driver.rules import replay

    cases = load_cases("driver_replay")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        runs = [[str(k) for k in run] for run in g["runs"]]
        sizes = {str(k): n for k, n in g["sizes"]}
        assert replay.predict(runs, sizes, g["budget"], g["min_runs"]) == [str(k) for k in want["out"]], (index, g)
        assert replay.still_useful(g["used"], g["predicted"]) == want["useful"], (index, g)
    assert any(c["expected"]["out"] for c in cases)


def test_driver_restorepoint_matches_the_lean_model():
    from av_driver.rules import restorepoint

    cases = load_cases("driver_restorepoint")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        assert restorepoint.kept(g["ages"], g["sizes"], g["max"], g["budget"]) == want["kept"], (index, g)
    assert any(len(c["expected"]["kept"]) > 10 for c in cases)


def test_driver_safemode_matches_the_lean_model():
    from av_driver.rules import safemode

    cases = load_cases("driver_safemode")["cases"]
    assert len(cases) >= 2000
    parts = (*safemode.OPTIONAL, "read", "status")
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        state = safemode.CLEAR
        for (kind, now), safe in zip(g["events"], want["safe"]):
            state = safemode.leave(state) if kind else safemode.crash(state, now)
            assert state[0] == safe, (index, g)
        assert list(state[1]) == want["recent"], (index, g)
        assert safemode.allowed(parts[g["part"]], state[0]) == want["allowed"], (index, g)
        assert safemode.watch(g["alive"], g["unchanged"], g["mounts"]) == want["watch"], (index, g)
    assert any(any(c["expected"]["safe"]) for c in cases)


def test_driver_repair_matches_the_lean_model():
    from av_driver.rules import repair

    cases = load_cases("driver_repair")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        found = repair.first_sound(iter(g["candidates"]))
        assert found == want["found"], (index, g)
        assert repair.verdict(g["current"], found) == want["verdict"], (index, g)
        assert repair.due(g["now"], g["last"], g["enabled"], g["mains"], g["busy"]) == want["due"], (index, g)
    assert any(c["expected"]["due"] for c in cases) and {c["expected"]["verdict"] for c in cases} == {"keep", "repaired", "lost"}


def test_driver_ring_matches_the_lean_model():
    from av_driver.rules import ring

    cases = load_cases("driver_ring")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        state, results = ring.new(g["buffers"]), []
        for op, value in g["ops"]:
            if op == 0:
                state, got = ring.submit(state, value)
            else:
                state, got = ring.complete(state, value), 0
            results.append(got)
        assert results == want["results"], (index, g)
        assert list(state[0]) == want["free"] and [list(p) for p in state[1]] == want["running"], (index, g)
        assert ring.deliver(g["done"], g["next"]) == (want["delivered"], want["after"]), (index, g)
    assert any(-1 in c["expected"]["results"] for c in cases) and any(c["expected"]["delivered"] for c in cases)


def test_driver_gpubatch_matches_the_lean_model():
    from av_driver.rules import gpubatch

    cases = load_cases("driver_gpubatch")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g = case["input"]
        got = [[list(slot) for slot in batch] for batch in gpubatch.pack(g["sizes"], g["capacity"], g["align"])]
        assert got == case["expected"]["batches"], (index, g)
    assert any(len(b) > 2 for c in cases for b in c["expected"]["batches"])


def test_driver_swap_matches_the_lean_model():
    from av_driver.rules import swap

    cases = load_cases("driver_swap")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        old, new = {f"t{n}": str(k) for n, k in g["old"]}, {f"t{n}": str(k) for n, k in g["new"]}
        assert swap.plan(old, new) == ([f"t{n}" for n in want["load"]], [f"t{n}" for n in want["free"]]), (index, g)
        held, usable = swap.outcome(old, new, {f"t{n}" for n in g["loaded"]}, g["inPlace"])
        assert usable == want["usable"] and held == {f"t{n}": str(k) for n, k in want["held"]}, (index, g)
    assert any(not c["expected"]["usable"] for c in cases) and any(not c["expected"]["load"] for c in cases)


def test_driver_save_matches_the_lean_model():
    from av_driver.rules import save

    cases = load_cases("driver_save")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        state = save.NEW
        for event, want in zip(case["input"]["events"], case["expected"]["states"]):
            state = save.step(state, event)
            assert list(state) == want, (index, case["input"])
    assert any(s[0] == "saved" for c in cases for s in c["expected"]["states"])


def test_driver_share_matches_the_lean_model():
    from av_driver.rules import share

    cases = load_cases("driver_share")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        state = share.NEW
        for op, want in zip(case["input"]["ops"], case["expected"]["states"]):
            kind, pid, alive = op
            ok = True
            if kind == 0:
                state, ok = share.join(state, pid)
            elif kind == 1:
                state = share.leave(state, pid)
            else:
                state = share.reap(state, set(alive))
            assert [sorted(state[0]), state[1], ok] == want, (index, case["input"])
    assert any(freed and not ok for c in cases for _, freed, ok in c["expected"]["states"])


def test_driver_layouts_matches_the_lean_model(monkeypatch):
    from av_driver.rules import layouts

    cases = load_cases("driver_layouts")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        files = {f["path"]: f["target"] for f in case["input"]["files"]}
        monkeypatch.setattr(layouts, "place", lambda layout, path, repo, commit, files=files: files[path])
        shown, problem = layouts.arrange("any", list(files), "r", "c")
        want = case["expected"]["shown"]
        assert (problem == "") == (want is not None), (index, case["input"])
        assert shown == ([] if want is None else [tuple(e) for e in want]), (index, case["input"])
    assert any(c["expected"]["shown"] is None for c in cases) and any(c["expected"]["shown"] for c in cases)


def test_driver_urls_matches_the_lean_model():
    from av_driver.rules import urls

    cases = load_cases("driver_urls")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        text, want = case["input"]["text"], case["expected"]["address"]
        got = urls.parse(text)
        assert (got is None) == (want is None), (index, text)
        if got is None:
            continue
        assert got.tensor == want["tensor"], (index, text)
        if "digest" in want:
            assert got.digest == want["digest"] and not got.project, (index, text)
        else:
            who = [got.remote, got.project] if got.remote else [got.project]
            assert (who, got.ref, list(got.path)) == (want["who"], want["ref"], want["path"]), (index, text)
        assert urls.render(got) == case["expected"]["spelled"] == text, (index, text)
    accepted = sum(c["expected"]["address"] is not None for c in cases)
    assert 500 <= accepted <= len(cases) - 500


def test_driver_guarantee_matches_the_lean_model():
    from av_driver.rules import guarantee

    cases = load_cases("driver_guarantee")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        given, want = case["input"], case["expected"]
        mode = given["mode"]
        files = [(str(number), [str(p) for p in pieces]) for number, pieces in given["files"]]
        present = [str(p) for p in given["present"]]
        assert guarantee.may_fetch(mode) == want["fetch"], (index, given)
        assert guarantee.accepts_commit(mode, given["verified"], given["allowed"]) == want["accepts"], (index, given)
        assert guarantee.verify_level(mode, given["level"]) == want["level"], (index, given)
        assert guarantee.ready(mode, [p for _n, pieces in files for p in pieces], present) == want["ready"], (index, given)
        assert guarantee.missing(files, present) == [str(n) for n in want["missing"]], (index, given)


def test_driver_difftree_matches_the_lean_model():
    from av_driver.rules import difftree

    cases = load_cases("driver_difftree")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        given, want = case["input"], case["expected"]
        before = {f"f{p}": str(h) for p, h in given["before"]}
        after = {f"f{p}": str(h) for p, h in given["after"]}
        added, removed, changed = difftree.sides(before, after)
        assert added == [f"f{p}" for p in want["added"]], (index, given)
        assert removed == [f"f{p}" for p in want["removed"]], (index, given)
        assert changed == [f"f{p}" for p in want["changed"]], (index, given)
        assert difftree.renames(before, after, added, removed) == [(f"f{a}", f"f{b}") for a, b in want["renamed"]], (index, given)


def test_driver_provenance_matches_the_lean_model():
    from av_driver.rules import provenance

    cases = load_cases("driver_provenance")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        given, want = case["input"], case["expected"]
        pieces = [str(d) for d in given["pieces"]]
        seen = [(place, str(d), whole) for place, d, whole in given["seen"]]
        assert [provenance.piece_state(i, d, seen) for i, d in enumerate(pieces)] == want["states"], (index, given)
        assert provenance.all_verified(pieces, seen) == want["all"], (index, given)


def test_driver_hints_match_the_lean_model():
    from av_driver.rules import hints

    cases = load_cases("driver_hints")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        given = case["input"]
        got = hints.ahead(given["pattern"], given["sizes"], given["after"], given["window"], given["budget"])
        assert got == case["expected"], (index, given)


def test_driver_agents_match_the_lean_model():
    from av_driver.rules import agents

    cases = load_cases("driver_agents")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        given = case["input"]
        rules = [(allow, mode) for allow, mode in given["rules"]]
        assert agents.decide(given["known"], given["frozen"], given["wanted"], rules) == case["expected"], (index, given)


def test_driver_archive_matches_the_lean_model():
    from av_driver.rules import archive

    cases = load_cases("driver_archive")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        given = case["input"]
        extents = [tuple(e) for e in given["extents"]]
        got = archive.problem(extents, given["size"], given["members"], given["ratio"]) is None
        assert got == case["expected"], (index, given)


def test_driver_seal_matches_the_lean_model():
    from av_driver.rules import seal

    cases = load_cases("driver_seal")["cases"]
    assert len(cases) >= 2000 and sum(c["expected"] for c in cases) > 100
    for index, case in enumerate(cases):
        given = case["input"]
        got = seal.runnable(given["unchanged"], given["released"], given["now"], given["expires"],
                            [tuple(f) for f in given["sealed"]], [tuple(f) for f in given["tree"]])
        assert got == case["expected"], (index, given)


def test_driver_workload_matches_the_lean_model():
    from av_server import workload_rules

    cases = load_cases("driver_workload")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        given, expected = case["input"], case["expected"]
        a, b, c, d = given["flags"]
        assert workload_rules.may_exchange(a, b, c, d, given["now"], given["expires"]) == expected["exchange"], (index, given)
        assert workload_rules.may_request(a, given["kind"], b, c, d) == expected["request"], (index, given)


def test_driver_policy_matches_the_lean_model():
    from av_driver.rules import policy

    cases = load_cases("driver_policy")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        given, expected = case["input"], case["expected"]
        assert policy.limit(given["local"], given["company"]) == expected["limit"], (index, given)
        assert policy.allows(given["modes"], given["mode"], given["signedOnly"], given["signed"]) == expected["allows"], (index, given)


def test_driver_pairing_matches_the_lean_model():
    from av_driver.rules import pairing

    cases = load_cases("driver_pairing")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        given = case["input"]
        assert pairing.usable(given["now"], given["expires"], given["used"]) == case["expected"]["usable"], (index, given)


def test_driver_peer_matches_the_lean_model():
    from av_driver.rules import peer

    cases = load_cases("driver_peer")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        given, expected = case["input"], case["expected"]
        p, r, s, i = given["paired"], given["revoked"], given["shared"], given["inProject"]
        assert peer.may_answer(p, r, s, i) == expected["answer"], (index, given)
        assert peer.may_listen(p, r, s) == expected["listen"], (index, given)


def test_driver_fabric_matches_the_lean_model():
    from av_driver.rules import fabric

    cases = load_cases("driver_fabric")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        given, expected = case["input"], case["expected"]
        scores = {name: score for name, score in given["members"]}
        assert sorted(fabric.owners(scores, given["copies"])) == sorted(expected["owners"]), (index, given)
        assert fabric.member_state(given["silent"]) == expected["state"], (index, given)
        assert fabric.may_serve(given["signed"], given["now"], given["issued"], given["expires"], given["same"],
                                given["inside"]) == expected["serve"], (index, given)


def test_driver_writeback_matches_the_lean_model():
    from av_driver.rules import writeback

    cases = load_cases("driver_writeback")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        given, expected = case["input"], case["expected"]
        assert writeback.decide(given["moved"], given["ours"], given["theirs"]) == expected["decide"], (index, given)
        assert writeback.due(given["quiet"], given["settle"], given["pending"], given["group"]) == expected["due"], (index, given)
        assert writeback.may_write(given["unsent"], given["incoming"], given["limit"]) == expected["write"], (index, given)
        assert writeback.advance(given["state"], given["event"]) == expected["advance"], (index, given)


def test_driver_lake_matches_the_lean_model():
    from av_driver.rules import lake

    cases = load_cases("driver_lake")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        given, expected = case["input"], case["expected"]
        assert lake.may_serve(given["pinned"], given["now"]) == expected["serve"], (index, given)
        assert lake.may_upload(given["seen"], given["current"]) == expected["upload"], (index, given)
        assert lake.record_holds(given["seen"], given["now"]) == expected["record"], (index, given)
        assert lake.conflict_name(given["path"], "S") == expected["conflict"], (index, given)


def test_driver_kernel_matches_the_lean_model():
    from av_driver.rules import kernelpath

    cases = load_cases("driver_kernelpath")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        given, expected = case["input"], case["expected"]
        assert kernelpath.path_accepted(given["path"]) == expected["path"], (index, given)
        offered = kernelpath.offer(given["complete"], given["verified"], given["protected"], given["writable"])
        assert offered == expected["offer"], (index, given)
        assert kernelpath.read_length(given["size"], given["offset"], given["length"]) == expected["read"], (index, given)


def test_driver_lazyblocks_matches_the_lean_model():
    from av_driver.rules import lazyblocks

    cases = load_cases("driver_lazyblocks")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        given, expected = case["input"], case["expected"]
        offset, length, block, limit, present = (given[k] for k in ("offset", "length", "block", "limit", "present"))
        assert list(lazyblocks.touched(offset, length, block)) == expected["touched"], (index, given)
        assert lazyblocks.to_fill(offset, length, block, limit, set(present)) == expected["fill"], (index, given)
        from_base, position = [], offset
        for base, start, count in lazyblocks.segments(offset, length, block, limit, set(present)):
            assert start == position and count > 0, (index, given)
            from_base += [base] * count
            position += count
        assert from_base == expected["from_base"], (index, given)
        assert lazyblocks.shortened(limit, offset) == expected["shortened"], (index, given)


def test_driver_quiet_matches_the_lean_model():
    from av_engine import quiet_rules

    cases = load_cases("driver_quiet")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        given, expected = case["input"], case["expected"]
        state = (given["mode"], given["until"], given["now"], given["triggered"], given["last"])
        assert quiet_rules.seen(given["triggered"], given["now"], given["last"]) == expected["seen"], (index, given)
        answer = quiet_rules.quiet(*state)
        assert answer == expected["quiet"], (index, given)
        limits = quiet_rules.limits(answer, given["prefetch"], given["memory"], given["idle"], given["mounts"])
        assert list(limits) == expected["limits"], (index, given)


def test_driver_refresh_matches_the_lean_model():
    from av_driver.rules import refresh

    cases = load_cases("driver_refresh")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        assert refresh.to_fetch(case["input"]["held"], case["input"]["new"]) == case["expected"], (index, case["input"])


def test_driver_ipcframe_matches_the_lean_model(monkeypatch):
    from av_engine import daemon_protocol

    cases = load_cases("driver_ipcframe")["cases"]
    assert len(cases) >= 2000
    monkeypatch.setattr(daemon_protocol.json, "loads", lambda text: text)  # the framing alone, whatever the payload says
    for index, case in enumerate(cases):
        given, expected = case["input"], case["expected"]
        monkeypatch.setattr(daemon_protocol, "MAX_FRAME_BYTES", given["limit"])
        stream = bytearray(given["stream"])

        def read(n, stream=stream):
            chunk = bytes(stream[: min(n, 3)])
            del stream[: len(chunk)]
            return chunk

        try:
            payload = daemon_protocol.decode_frame(read)
        except daemon_protocol.ProtocolError:
            assert expected is None, (index, given)
            continue
        assert expected is not None, (index, given)
        assert payload == bytes(expected["payload"]).decode("utf-8") and bytes(stream) == bytes(expected["rest"]), (index, given)


def test_driver_fastpath_matches_the_lean_model():
    from av_driver.rules import fastpath

    try:
        from av_driver import _fastread
    except ImportError:  # not built here: the Python rule is still compared
        _fastread = None
    cases = load_cases("driver_fastpath")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        given, expected = case["input"], case["expected"]
        pieces = [(start, count) for start, count in given["pieces"]]
        found = fastpath.covered(pieces, given["size"], given["offset"], given["length"])
        assert (None if found is None else [list(step) for step in found]) == expected["steps"], (index, given)
        if _fastread is not None:
            built = _fastread.plan(pieces, given["size"], given["offset"], given["length"])
            assert (None if built is None else [list(step) for step in built]) == expected["steps"], (index, given)
        armed = fastpath.may_arm(given["writable"], given["strict"], given["always"], given["safe"], given["plain"], given["active"])
        assert armed == expected["arm"], (index, given)
        assert fastpath.expired(given["age"] / 1000) == expected["expired"], (index, given)
        assert fastpath.way(given["enabled"], given["armable"], given["allowed"], given["one"], given["cached"],
                            given["handed"], given["others"]) == expected["way"], (index, given)


def test_the_hashing_window_matches_the_lean_model():
    from av_driver.rules import window

    cases = load_cases("driver_window")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        g = case["input"]
        done = [tuple(r) for r in g["done"]]
        assert window.reach(reversed(done), g["hashed"]) == case["expected"]["reach"], (index, g)


def test_the_hand_over_of_hashes_matches_the_lean_model():
    from av_driver.rules import handover

    cases = load_cases("driver_handover")["cases"]
    assert len(cases) >= 2000
    for index, case in enumerate(cases):
        held: set[int] = set()
        taken = []
        for kind, path in case["input"]["events"]:
            if kind == 2:
                taken.append(handover.take(held, path))
            else:
                handover.arrived(held, path, "a", "a" if kind == 0 else "b")
        assert taken == case["expected"]["taken"] and sorted(held) == case["expected"]["held"], (index, case["input"])


def test_planning_from_kept_offsets_is_the_same_plan():
    from itertools import accumulate

    from av_driver.rules import readplan

    for index, case in enumerate(load_cases("driver_read_plan")["cases"]):
        g = case["input"]
        starts = [0, *accumulate(g["sizes"])][:-1]
        assert (readplan.plan_read(g["sizes"], g["offset"], g["length"], starts)
                == readplan.plan_read(g["sizes"], g["offset"], g["length"])), (index, g)
