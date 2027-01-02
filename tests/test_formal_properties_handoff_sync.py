"""Properties proved in Handoff.lean / SyncRows.lean, checked on the real Python functions."""
from __future__ import annotations

import copy

from hypothesis import given, settings, strategies as st

from av_engine.handoff import _commit_parent, _validate_handoff_structural, upgrade_handoff
from av_engine.sync import normalize_commit_row, pick_default_branch

_notes = st.lists(st.text(max_size=5), max_size=3)
_v1 = st.fixed_dictionaries(
    {"avh_version": st.sampled_from(["1.0", "1"]), "generated_at": st.just("t"), "current_branch": st.just("main")},
    optional={"context_memory": st.fixed_dictionaries({"notes": _notes}),
              "lineage": st.just({"run_id": None, "parent_run_ids": [], "code_pointer": None}),
              "semantic_summary": st.one_of(st.none(), st.just({}))})


@settings(max_examples=100, deadline=None)
@given(_v1)
def test_upgrade_is_idempotent_preserves_notes_and_validates(doc):
    before = copy.deepcopy(doc)
    up = upgrade_handoff(doc)
    assert doc == before
    assert upgrade_handoff(up) == up
    if "context_memory" in doc:
        assert up["context_memory"]["notes"] == doc["context_memory"]["notes"]
    assert _validate_handoff_structural(up) == []


def test_v2_documents_are_returned_unchanged():
    doc = {"avh_version": "2.0", "x": 1}
    assert upgrade_handoff(doc) is doc


def test_commit_parent_prefers_registry_parent_hash():
    assert _commit_parent({"parent_hash": "h", "parents": ["p"]}) == "h"
    assert _commit_parent({"parents": ["p", "q"]}) == "p"
    assert _commit_parent({"parents": []}) is None and _commit_parent(None) is None


@settings(max_examples=100, deadline=None)
@given(st.lists(st.text("abc", min_size=1, max_size=2), max_size=3), st.one_of(st.none(), st.text("abc", max_size=2)),
       st.one_of(st.none(), st.text("xy", max_size=2)))
def test_normalize_commit_row_properties(parents, parent_hash, author):
    row = {"hash": "h", "parents": parents, "parent_hash": parent_hash, "author": author}
    out = normalize_commit_row(row)
    assert "parent_hash" not in out
    assert out["author"] and out["author"] == (author or "anonymous")
    assert out["parents"] == (parents or ([parent_hash] if parent_hash else []))


def test_default_branch_prefers_main_then_master():
    refs = {"p/zeta": "1", "p/master": "2", "p/main": "3"}
    assert pick_default_branch(refs, "p") == "main"
    del refs["p/main"]
    assert pick_default_branch(refs, "p") == "master"
    assert pick_default_branch({}, "p") is None
