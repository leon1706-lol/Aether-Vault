"""The processor versions of the conversion kernels at the edges, against numpy's own rounding."""
from __future__ import annotations

import math
import struct

import pytest

from av_driver.accel import twins

np = pytest.importorskip("numpy")

EDGES = [0.0, -0.0, 1.0, -1.5, 65504.0, 65519.0, 65520.0, 1e9, -1e9, 6.1e-5, 6.0e-5, 5.96e-8, 2.98e-8, 2.9e-8, 1e-12,
         math.inf, -math.inf, math.nan, 1.00048828125, 1.00146484375, 3.0e-5]


def f32(values):
    return np.array(values, dtype=np.float32)


def test_half_precision_both_ways_matches_numpy():
    source = f32(EDGES + list(np.random.default_rng(7).standard_normal(2000) * 100))
    halves = np.frombuffer(twins.convert(source.tobytes(), twins.F32_TO_F16), dtype=np.uint16)
    want = source.astype(np.float16)
    number = ~np.isnan(source)
    assert (halves[number] == want.view(np.uint16)[number]).all() and np.isnan(halves[~number].view(np.float16)).all()
    every = np.arange(1 << 16, dtype=np.uint16)
    wide = np.frombuffer(twins.convert(every.tobytes(), twins.F16_TO_F32), dtype=np.float32)
    np.testing.assert_array_equal(wide, every.view(np.float16).astype(np.float32))


def test_bfloat_keeps_nan_and_rounds_to_even():
    words = [0x7FC00001, 0x7F800001, 0x3F808000, 0x3F818000, 0x3F808001]
    got = struct.unpack("<5H", twins.convert(struct.pack("<5I", *words), twins.F32_TO_BF16))
    assert got == (0x7FC0, 0x7FC0, 0x3F80, 0x3F82, 0x3F81)
    back = struct.unpack("<5I", twins.convert(struct.pack("<5H", *got), twins.BF16_TO_F32))
    assert back == tuple(h << 16 for h in got)


def test_eight_bit_values_are_clamped_and_overflow_is_infinity():
    source = f32([0.5, 1.5, -2.5, 1000.0, -1000.0, math.nan])
    assert struct.unpack("<6b", twins.convert(source.tobytes(), twins.F32_TO_I8, 1.0)) == (0, 2, -2, 127, -128, 0)
    huge = np.frombuffer(twins.convert(struct.pack("<2b", 100, -100), twins.I8_TO_F32, 1e38), dtype=np.float32)
    assert huge[0] == math.inf and huge[1] == -math.inf
    with pytest.raises(KeyError):
        twins.run("av_unknown", None, [])


def test_a_card_that_cannot_even_be_closed_is_forgotten(monkeypatch):
    from av_driver.accel import loader
    from av_driver.errors import DriverError

    class Session:
        def close(self):
            raise DriverError("driver_required", "gone")

    monkeypatch.setitem(loader._sessions, ("cuda", 7), Session())
    loader._forget("cuda:7")
    assert ("cuda", 7) not in loader._sessions
