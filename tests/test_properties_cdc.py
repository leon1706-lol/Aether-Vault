"""Content-defined chunking properties (the invariants Cdc.lean proves step-wise), on the real C++ core."""
from __future__ import annotations

import os
import tempfile

import pytest
from hypothesis import given, settings, strategies as st

aether_core = pytest.importorskip("aether_core")

_P = settings(max_examples=120, deadline=None)
_params = st.sampled_from([(4, 8, 16), (2, 4, 8), (8, 16, 64), (5, 10, 40), (1, 2, 4)])


def _chunks(data: bytes, mn: int, avg: int, mx: int):
    fd, name = tempfile.mkstemp()
    try:
        os.write(fd, data)
        os.close(fd)
        return aether_core.chunk_and_hash_file(name, mn, avg, mx)
    finally:
        os.unlink(name)


@_P
@given(st.binary(min_size=1, max_size=600), _params)
def test_chunks_cover_the_input_in_order_with_min_size(data, params):
    mn, avg, mx = params
    chunks = _chunks(data, mn, avg, mx)
    assert sum(c["size"] for c in chunks) == len(data)
    offset = 0
    for c in chunks:
        assert c["offset"] == offset
        offset += c["size"]
    assert all(c["size"] >= mn for c in chunks[:-1])


@_P
@given(st.binary(min_size=1, max_size=600), _params)
def test_chunking_is_deterministic(data, params):
    assert _chunks(data, *params) == _chunks(data, *params)


@_P
@given(st.binary(min_size=64, max_size=400), st.binary(min_size=1, max_size=40), _params)
def test_appending_bytes_keeps_the_leading_chunks_edit_locality(data, tail, params):
    mn, avg, mx = params
    before, after = _chunks(data, mn, avg, mx), _chunks(data + tail, mn, avg, mx)
    keep = max(0, len(before) - 2)
    assert [c["hash"] for c in before[:keep]] == [c["hash"] for c in after[:keep]]
