"""The import rules (`av_integrations.rules`) against their Lean models."""
from __future__ import annotations

import pytest
from av_areas.system.service.formal import load_cases
from av_integrations.rules.health import health
from av_integrations.rules.compose import join
from av_integrations.rules.order import order
from av_integrations.rules.sync import judge, step
from av_integrations.rules.history import order_revisions
from av_integrations.rules.journal import still_to_do, to_write
from av_integrations.rules.paths import case_twins
from av_integrations.rules.plugins import host_allowed, index_verdict, install_verdict, unmet
from av_integrations.rules.refnames import flat_names


def test_order_matches_the_lean_model():
    cases = load_cases("import_order")["cases"]
    assert len(cases) >= 500
    for index, case in enumerate(cases):
        revisions = [(str(i), [str(p) for p in parents]) for i, parents in case["input"]["revisions"]]
        order, why = order_revisions(revisions)
        expected = case["expected"]["order"]
        assert (order if not why else None) == (None if expected is None else [str(i) for i in expected]), index
    assert {c["expected"]["order"] is None for c in cases} == {True, False}


def test_names_match_the_lean_model():
    # The model numbers names in the order it is given them; `flat_names` gives each distinct name once, sorted.
    for index, case in enumerate(load_cases("ref_name_map")["cases"]):
        bases = sorted(set(case["input"]["bases"]))
        got = flat_names(bases)
        assert len({value.lower() for value in got.values()}) == len(bases), index
        if case["input"]["bases"] == bases:
            assert [got[b] for b in bases] == case["expected"]["names"], (index, bases)


def test_case_twins_match_the_lean_model():
    cases = load_cases("import_path")["cases"]
    assert len(cases) >= 400
    for index, case in enumerate(cases):
        assert [list(t) for t in case_twins(case["input"]["paths"])] == case["expected"]["twins"], index
    assert {bool(c["expected"]["twins"]) for c in cases} == {True, False}


def test_install_verdicts_match_the_lean_model():
    cases = load_cases("plugin_trust")["cases"]
    assert len(cases) == 8
    for case in cases:
        given = case["input"]
        assert install_verdict(given["listed"], given["blocked"], given["allow"]) == case["expected"]["verdict"], given


def test_plugin_hosts_match_the_lean_model():
    cases = load_cases("plugin_hosts")["cases"]
    for case in cases:
        assert host_allowed(**case["input"]) is case["expected"]["allowed"], case["input"]
    assert {c["expected"]["allowed"] for c in cases} == {True, False}


def test_index_verdicts_match_the_lean_model():
    cases = load_cases("store_index")["cases"]
    for case in cases:
        assert index_verdict(**case["input"]) == case["expected"]["verdict"], case["input"]
    assert {c["expected"]["verdict"] for c in cases} == {"ok", "older", "expired"}


def test_version_ranges_match_the_lean_model():
    cases = load_cases("plugin_compat")["cases"]
    assert len(cases) >= 500
    for case in cases:
        given = case["input"]
        got = unmet({"av": given["range"]}, {"av": given["version"]})
        assert (got == []) == case["expected"]["satisfies"], given
    assert unmet({"driver": ""}, {}) == ["driver"]


def test_health_matches_the_lean_model():
    cases = load_cases("migration_status")["cases"]
    assert len(cases) >= 400
    for index, case in enumerate(cases):
        parts = [(done, total) for done, total in case["input"]["parts"]]
        assert health(parts, case["input"]["problems"]) == case["expected"]["health"], index
    assert {c["input"]["problems"] > 0 for c in cases} == {True, False}


def test_sync_matches_the_lean_model():
    cases = load_cases("sync_decision")["cases"]
    assert len(cases) >= 800

    def text(value):
        return None if value is None else str(value)

    def boxed(value):
        return None if value is None else (text(value[0]),)

    for index, case in enumerate(cases):
        given, expected = case["input"], case["expected"]
        out = step(text(given["base"]), text(given["here"]), text(given["there"]), boxed(given["seen"]),
                   given["follows"], given["two_way"], given["policy"])
        assert out == (expected["decision"], text(expected["here"]), text(expected["there"]), boxed(expected["kept"]),
                       text(expected["base"]), boxed(expected["seen"])), index
    assert {c["expected"]["decision"] for c in cases} == {"same", "ours", "theirs", "conflict", "open"}
    with pytest.raises(ValueError):
        step("a", "b", "c", policy="whoever")


def test_sync_takes_a_new_value_that_follows_and_never_writes_to_the_source_unasked():
    assert judge("a", "a", "b") == "theirs"
    assert step("a", "a", "b").here == "b"
    out = step("a", "b", "a")  # only AV changed it; one way, so the source keeps what it has
    assert (out.decision, out.there, out.base) == ("ours", "a", "a")


def test_composing_matches_the_lean_model():
    cases = load_cases("migration_compose")["cases"]
    assert len(cases) >= 300
    for index, case in enumerate(cases):
        history = [str(i) for i in case["input"]["history"]]
        runs = [(str(s), str(i), "" if c is None else str(c)) for s, i, c in case["input"]["runs"]]
        items, links = join(history, runs)
        assert items == [("" if s == 0 else str(s), str(i)) for s, i in case["expected"]["items"]], index
        assert links == [(str(s), str(i), str(c)) for s, i, c in case["expected"]["links"]], index
    assert any(case["expected"]["links"] for case in cases)


def test_stopped_runs_match_the_lean_model():
    cases = load_cases("migration_resume")["cases"]
    assert len(cases) >= 300
    for index, case in enumerate(cases):
        order = [str(i) for i in case["input"]["order"]]
        done: list[str] = []
        for stop in case["input"]["stops"]:
            done += still_to_do(order, done)[:stop]
        assert done == [str(i) for i in case["expected"]["done"]], index


def test_the_refs_left_to_write_match_the_lean_model():
    cases = load_cases("migration_finalize")["cases"]
    assert len(cases) >= 300
    for index, case in enumerate(cases):
        held = {str(i): str(value) for i, value in enumerate(case["input"]["refs"])}
        moves = [(str(ref), str(commit)) for ref, commit in case["input"]["moves"]]
        written = [[int(ref), int(commit)] for ref, commit in to_write(held, moves)]
        assert written == case["expected"]["write"], index
    assert {bool(c["expected"]["write"]) for c in cases} == {True, False}


def test_the_project_order_matches_the_lean_model():
    cases = load_cases("migration_order")["cases"]
    assert len(cases) >= 400
    for index, case in enumerate(cases):
        needs = {str(p): [str(n) for n in own] for p, own in enumerate(case["input"]["needs"])}
        found, stuck = order(list(needs), needs)
        assert found == [str(p) for p in case["expected"]["order"]], index
        assert stuck == [str(p) for p in case["expected"]["stuck"]], index
    assert any(case["expected"]["stuck"] for case in cases)
