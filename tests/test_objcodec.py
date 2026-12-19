"""avz1: the compressed object form. Ids are always the sha256 of the raw bytes."""
import io
import os
import random

import pytest
from hypothesis import given, settings, strategies as st

from av_server import objcodec as oc


def weights(n: int, seed: int = 1) -> bytes:
    rng = random.Random(seed)
    return b"".join(bytes((rng.choice((0x3C, 0x3D, 0xBC, 0xBD)), rng.randrange(256))) for _ in range(n // 2))


def encode(raw: bytes, stride: int) -> bytes:
    out = io.BytesIO()
    assert oc.encode_stream(io.BytesIO(raw), len(raw), out, stride) == len(out.getvalue())
    return out.getvalue()


def decode(blob: bytes, max_raw=None) -> bytes:
    return b"".join(oc.iter_decoded(io.BytesIO(blob), max_raw))


@pytest.mark.parametrize("stride", oc.STRIDES)
@pytest.mark.parametrize("size", [0, 1, 3, 4, 5, oc.BLOCK - 1, oc.BLOCK, oc.BLOCK + 3])
def test_round_trip_for_every_stride_and_block_edge(stride, size):
    raw = weights(size) if size % 2 == 0 else os.urandom(size)
    assert decode(encode(raw, stride)) == raw


@settings(max_examples=60, deadline=None)
@given(raw=st.binary(max_size=5000), stride=st.sampled_from(oc.STRIDES))
def test_round_trip_property(raw, stride):
    assert decode(encode(raw, stride)) == raw


def test_grouping_helps_weight_like_data_and_random_data_stays_raw():
    raw = weights(2 * oc.MIN_SIZE)
    assert oc.pick_stride(raw[:oc.SAMPLE]) == 2
    assert len(encode(raw, 2)) < len(raw) * 0.9
    assert oc.pick_stride(os.urandom(oc.SAMPLE)) is None
    assert oc.pick_stride(b"") is None


def test_group_and_ungroup_are_inverse_for_ragged_lengths():
    for n in range(0, 20):
        data = bytes(range(n))
        for stride in oc.STRIDES:
            assert oc.ungroup(oc.group(data, stride), stride) == data


def test_headers_are_validated():
    good = oc.header(oc.CODEC_ZSTD, 2, 10)
    assert oc.parse_header(good) == (oc.CODEC_ZSTD, 2, 10)
    for bad in (b"", b"AVZ", b"XXXX" + good[4:], oc.MAGIC + bytes((9, 1)) + bytes(8), oc.MAGIC + bytes((1, 3)) + bytes(8),
                oc.MAGIC + bytes((0, 2)) + bytes(8)):
        with pytest.raises(oc.CodecError):
            oc.parse_header(bad)


def test_damaged_input_is_refused_not_misread():
    blob = encode(weights(4096), 2)
    with pytest.raises(oc.CodecError, match="truncated"):
        decode(blob[:-5])
    with pytest.raises(oc.CodecError):
        decode(blob + b"x")
    lie = bytearray(blob)
    lie[6:14] = (10**12).to_bytes(8, "little")
    with pytest.raises(oc.CodecError):
        decode(bytes(lie))
    with pytest.raises(oc.CodecError, match="exceeds"):
        decode(blob, max_raw=100)
    garbage = oc.header(oc.CODEC_ZSTD, 1, 50) + os.urandom(80)
    with pytest.raises(oc.CodecError):
        decode(garbage)
    short = bytearray(blob)
    short[6:14] = (10).to_bytes(8, "little")  # declares fewer bytes than the frame holds
    with pytest.raises(oc.CodecError):
        decode(bytes(short))


def test_encoding_a_source_shorter_than_declared_fails():
    with pytest.raises(oc.CodecError, match="ended before"):
        oc.encode_stream(io.BytesIO(b"abc"), 10, io.BytesIO(), 1)


def test_stored_wrapper_keeps_magic_prefixed_data_unambiguous(tmp_path):
    raw = oc.MAGIC + b"\x01\x01" + bytes(8) + b"payload"
    out = io.BytesIO()
    oc.wrap_stored(io.BytesIO(raw), len(raw), out)
    path = tmp_path / "o"
    path.write_bytes(out.getvalue())
    assert oc.is_encoded(path) and b"".join(oc.iter_object(path)) == raw and oc.decoded_size(path) == len(raw)
    with pytest.raises(oc.CodecError):
        decode(oc.header(oc.CODEC_STORED, 1, 5) + b"ab")
    with pytest.raises(oc.CodecError):
        decode(oc.header(oc.CODEC_STORED, 1, 2) + b"abc")


def test_plain_and_missing_files(tmp_path):
    plain = tmp_path / "p"
    plain.write_bytes(b"hello")
    short = tmp_path / "s"
    short.write_bytes(b"")
    assert not oc.is_encoded(plain) and b"".join(oc.iter_object(plain)) == b"hello" and oc.decoded_size(plain) is None
    assert b"".join(oc.iter_object(short)) == b""
    assert not oc.is_encoded(tmp_path / "gone") and not oc.starts_with_magic(tmp_path / "gone")
    assert oc.decoded_size(tmp_path / "gone") is None
