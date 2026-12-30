from hypothesis import given
from hypothesis import strategies as st

from av_integrations.rules.history import order_revisions
from av_integrations.rules.refnames import LONGEST, flat_name, flat_names
from av_server.refnames import ref_name_problem


def test_order():
    assert order_revisions([("m", ["a", "b"]), ("b", ["r"]), ("a", ["r"]), ("r", [])]) == (["r", "a", "b", "m"], "")
    assert order_revisions([("x", []), ("y", [])]) == (["x", "y"], "")
    assert order_revisions([("a", []), ("a", [])]) == ([], "twice: a")
    assert order_revisions([("a", ["z"])]) == ([], "unknown parent: z")
    assert order_revisions([("a", ["b"]), ("b", ["a"])])[1].startswith("cycle")
    assert order_revisions([("a", ["a"])]) == ([], "cycle: a")
    long = [(str(n), [str(n - 1)] if n else []) for n in range(20_000)]
    assert order_revisions(list(reversed(long)))[0] == [str(n) for n in range(20_000)]


@given(st.lists(st.lists(st.integers(0, 12), max_size=3), max_size=12))
def test_parents_always_come_first(shape):
    revisions = [(str(n), [str(p % n) for p in above] if n else []) for n, above in enumerate(shape)]
    order, why = order_revisions(list(reversed(revisions)))
    assert why == "" and sorted(order) == sorted(i for i, _ in revisions)
    assert all(order.index(p) < order.index(i) for i, above in revisions for p in above)


def test_names():
    got = flat_names(["main", "Main", "feature/x", "feature-x", ".hidden", "a..b", "x.lock", "", "ü"])
    assert got["Main"] == "Main" and got["main"] == "main-2"
    assert got["feature-x"] == "feature-x" and got["feature/x"] == "feature-x-2"
    assert got[".hidden"] == "hidden" and got["a..b"] == "a.b" and got["x.lock"] == "x-lock"
    assert {got[""], got["ü"]} == {"unnamed", "-"}


@given(st.lists(st.text(max_size=250), max_size=30))
def test_every_name_is_valid_and_its_own(names):
    got = flat_names(names)
    assert set(got) == set(names)
    assert len({value.lower() for value in got.values()}) == len(got)
    for value in got.values():
        assert ref_name_problem(value) is None and "/" not in value
    assert got == flat_names(reversed(names))
    assert all(len(flat_name(n)) <= LONGEST + 5 for n in names)


def test_a_long_name_is_cut_to_the_stated_length():
    assert flat_name("a" * 500) == "a" * 180
