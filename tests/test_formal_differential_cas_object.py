"""`casobj.canonical_bytes` against its Lean model."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases
from av_engine.casobj import canonical_bytes, object_id


def test_python_matches_the_lean_model():
    cases = load_cases("cas_object")["cases"]
    assert len(cases) >= 200
    for index, case in enumerate(cases):
        g = case["input"]
        exclude = tuple(g["exclude"])
        doc = {k: g["doc"][k] for k in g["order"]}
        assert canonical_bytes(doc, exclude=exclude).decode() == case["expected"]["bytes"], (index, g)
        reordered = {k: doc[k] for k in reversed(list(doc))}
        assert canonical_bytes(reordered, exclude=exclude) == canonical_bytes(doc, exclude=exclude)
        assert object_id(reordered, exclude=exclude) == object_id(doc, exclude=exclude)


def test_the_excluded_key_never_changes_the_id():
    base = {"a": 1, "b": 2}
    ex = ("signature",)
    assert object_id({**base, "signature": {"x": 1}}, exclude=ex) == object_id({**base, "signature": "other"}, exclude=ex) \
        == object_id(base, exclude=ex)


def test_the_default_id_covers_every_key_including_the_signature():
    base = {"a": 1, "b": 2}
    assert object_id({**base, "signature": {"x": 1}}) != object_id(base)
