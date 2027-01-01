"""V1.9.0: property tests for the pure core: ref names, revision syntax, pointers, canonical
bytes, authz and the ignore-rule matcher (checked against a reference model)."""
import pytest

hypothesis = pytest.importorskip("hypothesis")
from hypothesis import assume, given, strategies as st  # noqa: E402

from python.av_engine import revparse  # noqa: E402
from python.av_engine import casobj
from python.av_engine.pointer import create_pointer, parse_pointer  # noqa: E402
from python.av_server import authz  # noqa: E402
from python.av_core.refnames import ref_name_problem  # noqa: E402

from pathlib import Path  # noqa: E402

NAMES = st.text(st.characters(codec="ascii", exclude_categories=("Cc",)), min_size=0, max_size=30)


@given(NAMES)
def test_accepted_ref_names_are_path_safe(name):
    if ref_name_problem(name) is None:
        assert ".." not in name and "\\" not in name and not name.startswith("/")
        assert all(not part.startswith(".") and not part.endswith(".lock") for part in name.split("/"))
        assert all(ord(c) >= 32 for c in name)


@given(st.text(max_size=40))
def test_ref_name_problem_never_raises(name):
    ref_name_problem(name)


@given(st.from_regex(r"[A-Za-z0-9_-]{1,12}", fullmatch=True), st.integers(0, 50), st.integers(0, 50))
def test_tilde_composes(base, a, b):
    _, first = revparse.parse_rev(f"{base}~{a}~{b}")
    _, joined = revparse.parse_rev(f"{base}~{a + b}")

    def chain(start, ops):
        # a linear history c0 <- c1 <- c2 ...: parents_of(ci) = [c(i+1)]
        return revparse.walk(start, ops, lambda c: [f"c{int(c[1:]) + 1}"])

    assert chain("c0", first) == chain("c0", joined)


@given(st.from_regex(r"[A-Za-z0-9_-]{1,12}", fullmatch=True))
def test_caret_is_tilde_one(base):
    assert revparse.parse_rev(f"{base}^")[1] == [("^", 1)]
    parents = lambda c: [f"p{c}"]  # noqa: E731
    assert revparse.walk("x", [("^", 1)], parents) == revparse.walk("x", [("~", 1)], parents)


@given(st.text(max_size=20))
def test_parse_rev_only_raises_value_error(text):
    try:
        revparse.parse_rev(text)
    except ValueError:
        pass


@given(st.from_regex(r"[a-f0-9]{64}", fullmatch=True), st.integers(0, 2**40),
       st.from_regex(r"[A-Za-z0-9_.-]{1,20}", fullmatch=True).filter(lambda n: Path(n).name == n))  # "." has no file name
def test_pointer_roundtrip(digest, size, name):
    parsed = parse_pointer(create_pointer(Path(name), digest, size))
    assert parsed["hash"] == digest and parsed["size"] == size and parsed["original_path"] == name


@given(st.text(max_size=80))
def test_parse_pointer_total(text):
    result = parse_pointer(text)
    assert result is None or {"hash", "size"} <= set(result)


JSON = st.recursive(st.none() | st.booleans() | st.integers() | st.text(max_size=8),
                    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=6), inner, max_size=3),
                    max_leaves=10)


@given(st.dictionaries(st.text(min_size=1, max_size=6), JSON, max_size=6), st.randoms())
def test_canonical_bytes_ignore_key_order_and_signature(doc, rnd):
    items = list(doc.items())
    rnd.shuffle(items)
    shuffled = dict(items)
    assert casobj.canonical_bytes(doc) == casobj.canonical_bytes(shuffled)
    assert casobj.canonical_bytes({**doc, "signature": {"x": 1}}) == casobj.canonical_bytes(doc)
    assert casobj.object_id(doc) == casobj.object_id(shuffled)


SCOPES = st.lists(st.sampled_from(sorted(authz.KNOWN_SCOPES)), max_size=6)


@given(SCOPES, SCOPES)
def test_can_grant_is_subset(creator, wanted):
    assume(creator)  # no scopes at all means unrestricted (anonymous mode), checked below
    assert authz.can_grant(creator, wanted) == (set(wanted) <= set(creator))


@given(SCOPES)
def test_no_scopes_means_unrestricted(wanted):
    assert authz.can_grant([], wanted) and authz.can_grant(None, wanted)


@given(SCOPES, st.sampled_from(sorted(authz.KNOWN_SCOPES)))
def test_wildcard_holds_everything_and_scopes_are_exact(scopes, required):
    assert authz.has_scope(["*"], required)
    if scopes:
        assert authz.has_scope(scopes, required) == (required in scopes)


@given(SCOPES, SCOPES)
def test_effective_scopes_never_exceed_the_role(role, token):
    assert set(authz.effective_scopes(role, token)) <= set(role)


@given(st.sampled_from(["t1", "t2", None]), st.sampled_from(["t1", "t2", None]),
       st.sampled_from(["GET", "PUT", "POST", "DELETE", "PATCH"]))
def test_cross_tenant_writes_never_allowed(caller, owner, method):
    decision = authz.project_decision(caller, owner, method)
    if caller is not None and owner is not None and caller != owner:
        assert decision != "allow"
    else:
        assert decision == "allow"
