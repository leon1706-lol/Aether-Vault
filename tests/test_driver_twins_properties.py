"""Random inputs through the Python rule and the C++ that does the same job, side by side."""
from __future__ import annotations

import importlib.util

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from av_sdk import storage

PLAN = importlib.util.find_spec("av_driver") and importlib.util.find_spec("av_driver._fastread")


@pytest.mark.skipif(not PLAN, reason="the compiled read path is not built here")
@settings(max_examples=400, deadline=None)
@given(st.lists(st.tuples(st.integers(0, 3), st.integers(1, 9)), max_size=8), st.integers(0, 4), st.integers(0, 90), st.integers(0, 90))
def test_the_compiled_read_plan_is_the_rule(gaps, tail, offset, length):
    from av_driver import _fastread
    from av_driver.rules import fastpath

    pieces, end = [], 0
    for gap, count in gaps:  # sorted and never overlapping, as arming keeps them
        pieces.append((end + gap, count))
        end += gap + count
    size = end + tail
    built, ruled = _fastread.plan(pieces, size, offset, length), fastpath.covered(pieces, size, offset, length)
    assert (None if built is None else [tuple(step) for step in built]) == ruled


@pytest.mark.parametrize("backend", [name for name in storage.ungroup_backends() if name != "python"])
@settings(max_examples=200, deadline=None)
@given(data=st.binary(max_size=700), stride=st.integers(1, 9))
def test_every_compiled_ungroup_is_the_python_one(backend, data, stride):
    assert storage.ungroup(data, stride, backend) == storage.ungroup(data, stride, "python")
