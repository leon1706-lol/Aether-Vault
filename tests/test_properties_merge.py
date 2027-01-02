"""V1.9.0: merge laws on generated flat trees, and the merge-base algebra on generated DAGs."""
import pytest

hypothesis = pytest.importorskip("hypothesis")
from hypothesis import given, strategies as st  # noqa: E402

from python.av_engine.merge import find_merge_base, summarize_changes, three_way_tree_merge  # noqa: E402

PATHS = st.sampled_from(["a", "b", "c", "d/e", "d/f"])
ENTRY = st.fixed_dictionaries({"hash": st.sampled_from(["h1", "h2", "h3"]), "size": st.integers(0, 3)})
TREE = st.dictionaries(PATHS, ENTRY, max_size=5)


@given(TREE, TREE, TREE)
def test_result_keys_are_within_the_union(base, ours, theirs):
    merged, _ = three_way_tree_merge(base, ours, theirs)
    assert set(merged) <= set(base) | set(ours) | set(theirs)


@given(TREE, TREE)
def test_unchanged_ours_takes_theirs_without_conflict(base, theirs):
    merged, conflicts = three_way_tree_merge(base, base, theirs)
    assert conflicts == [] and merged == theirs


@given(TREE, TREE)
def test_unchanged_theirs_keeps_ours_without_conflict(base, ours):
    merged, conflicts = three_way_tree_merge(base, ours, base)
    assert conflicts == [] and merged == ours


@given(TREE, TREE)
def test_identical_sides_never_conflict(base, side):
    merged, conflicts = three_way_tree_merge(base, side, side)
    assert conflicts == [] and merged == side


@given(TREE, TREE, TREE)
def test_conflict_set_is_symmetric(base, ours, theirs):
    assert three_way_tree_merge(base, ours, theirs)[1] == three_way_tree_merge(base, theirs, ours)[1]


@given(TREE, TREE, TREE)
def test_untouched_paths_survive_and_conflicts_are_absent(base, ours, theirs):
    merged, conflicts = three_way_tree_merge(base, ours, theirs)
    for path in base:
        if ours.get(path) == base[path] and theirs.get(path) == base[path]:
            assert merged[path] == base[path]
    assert not set(conflicts) & set(merged)


@given(TREE, TREE, TREE)
def test_merge_partitions_every_path(base, ours, theirs):
    merged, conflicts = three_way_tree_merge(base, ours, theirs)
    for path in set(base) | set(ours) | set(theirs):
        if path not in merged and path not in conflicts:  # resolved as a deletion: some side dropped it
            assert ours.get(path) is None or theirs.get(path) is None


@given(TREE, TREE)
def test_summarize_changes_is_antisymmetric(before, after):
    added, removed, changed = summarize_changes(before, after)
    assert summarize_changes(after, before) == (removed, added, changed)
    assert summarize_changes(before, before) == (0, 0, 0)


DAG = st.integers(2, 8).flatmap(lambda n: st.tuples(*[
    st.lists(st.integers(0, max(i - 1, 0)), max_size=2, unique=True) if i else st.just([]) for i in range(n)
]))


def _loader(dag):
    return lambda h: {"parents": [f"c{p}" for p in dag[int(h[1:])]]} if h.startswith("c") and int(h[1:]) < len(dag) else None


def _ancestors(dag, node):
    seen, stack = set(), [node]
    while stack:
        n = stack.pop()
        if n not in seen:
            seen.add(n)
            stack.extend(dag[n])
    return seen


@given(DAG, st.data())
def test_merge_base_is_a_common_ancestor_and_none_means_disjoint(dag, data):
    a = data.draw(st.integers(0, len(dag) - 1))
    b = data.draw(st.integers(0, len(dag) - 1))
    base = find_merge_base(_loader(dag), f"c{a}", f"c{b}")
    common = _ancestors(dag, a) & _ancestors(dag, b)
    if base is None:
        assert not common
    else:
        assert int(base[1:]) in common
    assert find_merge_base(_loader(dag), f"c{a}", f"c{a}") == f"c{a}"
    assert (base is None) == (find_merge_base(_loader(dag), f"c{b}", f"c{a}") is None)
