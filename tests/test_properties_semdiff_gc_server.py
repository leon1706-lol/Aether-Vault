"""V1.9.0: property tests for semdiff, the GC mark phase and the server's pure rule modules."""
import pytest

hypothesis = pytest.importorskip("hypothesis")
from hypothesis import given, strategies as st  # noqa: E402

from python.av_engine.semdiff import diff_trees  # noqa: E402
from python.av_server import authz  # noqa: E402
from python.av_server.budget_rules import exceeded_dims  # noqa: E402
from python.av_server.gc_mark import TreeRow, mark_alive  # noqa: E402

PATHS = st.sampled_from(["a", "b", "m.safetensors", "d/x.parquet", "ck.pt"])
LAYER = st.fixed_dictionaries({"name": st.sampled_from(["l0", "l1", "l2"]), "hash": st.sampled_from(["h1", "h2", "h3"]), "size": st.integers(0, 50)})
ENTRY = st.fixed_dictionaries({"hash": st.sampled_from(["x1", "x2", "x3"]), "size": st.integers(0, 100)},
                              optional={"layers": st.lists(LAYER, max_size=3, unique_by=lambda l: l["name"])})
TREE = st.dictionaries(PATHS, ENTRY, max_size=5)


@given(TREE)
def test_semdiff_of_a_tree_with_itself_has_no_changes(tree):
    d = diff_trees(tree, tree)
    assert d["files"]["added"] == [] and d["files"]["removed"] == [] and d["files"]["changed"] == []


@given(TREE, TREE)
def test_semdiff_added_and_removed_swap_when_the_sides_swap(a, b):
    fwd, back = diff_trees(a, b)["files"], diff_trees(b, a)["files"]
    assert fwd["added"] == back["removed"] and fwd["removed"] == back["added"] and fwd["changed"] == back["changed"]


@given(TREE, TREE)
def test_semdiff_partitions_the_union_of_paths(a, b):
    f = diff_trees(a, b)["files"]
    paths = {k: {e["path"] for e in f[k]} for k in ("added", "removed", "changed")}
    assert paths["added"] == set(b) - set(a) and paths["removed"] == set(a) - set(b)
    assert paths["changed"] == {p for p in set(a) & set(b) if a[p]["hash"] != b[p]["hash"]}


ROWS = st.lists(st.builds(
    TreeRow, st.sampled_from(["t1", "t2"]), st.sampled_from(["r0", "r1", "r2", "r3"]),
    st.one_of(st.none(), st.sampled_from(["r0", "r1", "r2", "r3"])),
    st.one_of(st.none(), st.sampled_from(["o1", "o2", "o3"])),
    st.one_of(st.none(), st.lists(st.fixed_dictionaries({"hash": st.sampled_from(["l1", "l2"])}), max_size=2)),
    st.one_of(st.none(), st.lists(st.fixed_dictionaries({"hash": st.sampled_from(["c1", "c2"])}), max_size=2)),
    st.one_of(st.none(), st.sampled_from(["b1", "b2"])),
), max_size=12)
ROOTS = st.lists(st.tuples(st.sampled_from(["t1", "t2"]), st.one_of(st.none(), st.sampled_from(["r0", "r1", "r2", "r3"]))), max_size=4)


@given(ROWS, ROOTS)
def test_gc_alive_set_is_monotone_in_the_roots(rows, roots):
    full, _, _ = mark_alive(rows, roots)
    for i in range(len(roots)):
        part, _, _ = mark_alive(rows, roots[:i])
        for tenant, alive in part.items():
            assert alive <= full.get(tenant, set())


@given(ROWS, ROOTS)
def test_gc_never_marks_across_tenants(rows, roots):
    alive, _, _ = mark_alive(rows, roots)
    for tenant, objs in alive.items():
        own = {h for r in rows if r.tenant_id == tenant for h in ([r.object_hash] if r.object_hash else [])
               + [x["hash"] for x in (r.layers or [])] + [x["hash"] for x in (r.chunks or [])] + ([r.blocks] if r.blocks else [])}
        assert objs <= own


@given(ROWS, ROOTS)
def test_gc_mark_is_idempotent_and_order_independent_for_roots(rows, roots):
    a, _, _ = mark_alive(rows, roots)
    b, _, _ = mark_alive(list(rows), list(reversed(roots)))
    assert a == b


@given(st.floats(0, 100), st.one_of(st.none(), st.floats(0, 100)), st.integers(0, 100), st.one_of(st.none(), st.integers(0, 100)),
       st.integers(0, 100), st.one_of(st.none(), st.integers(0, 100)))
def test_budget_dimension_exceeded_iff_strictly_over(cu, cl, su, sl, tu, tl):
    dims = exceeded_dims(cu, cl, su, sl, tu, tl)
    assert ("compute_seconds" in dims) == (cl is not None and cu > cl)
    assert ("storage_bytes" in dims) == (sl is not None and su > sl)
    assert ("steps" in dims) == (tl is not None and tu > tl)


SCOPES = st.lists(st.sampled_from(sorted(authz.ALL_SCOPES) if hasattr(authz, "ALL_SCOPES") else ["read", "write", "admin"]), max_size=5)


@given(SCOPES, SCOPES)
def test_effective_scopes_never_exceed_the_role(role, token):
    assert set(authz.effective_scopes(role, token)) <= set(role)


@given(SCOPES, SCOPES)
def test_can_grant_is_monotone(creator, perms):
    if authz.can_grant(creator, perms):
        assert authz.can_grant(creator, perms[: len(perms) // 2])
