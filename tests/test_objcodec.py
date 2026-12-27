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


def test_one_range_header_is_parsed_and_anything_else_is_the_whole_object():
    from av_server.server import _one_range

    assert _one_range("bytes=0-9", 100) == (0, 10) and _one_range("bytes=90-", 100) == (90, 100)
    assert _one_range("bytes=50-500", 100) == (50, 100)
    for header in ("", "bytes=100-", "bytes=9-3", "bytes=1-2,4-5", "bytes=-5", "items=1-2"):
        assert _one_range(header, 100) is None


@pytest.mark.parametrize("stride", [1, 2, 4])
@pytest.mark.parametrize("length", [0, 1, oc.BLOCK - 1, oc.BLOCK, oc.BLOCK + 3, 3 * oc.BLOCK + 12345])
def test_every_range_of_a_framed_object_is_the_range_of_its_bytes(tmp_path, stride, length):
    raw = (os.urandom(97) * (length // 97 + 1))[:length]
    path = tmp_path / "object"
    with open(path, "wb") as out:
        oc.encode_stream(io.BytesIO(raw), len(raw), out, stride)
    assert b"".join(oc.iter_object(path)) == raw
    edges = sorted({0, 1, length, max(0, length - 1), oc.BLOCK, oc.BLOCK - 1, 2 * oc.BLOCK + 5, length // 2})
    for start in edges:
        for end in (None, start, start + 1, start + oc.BLOCK + 1):
            assert b"".join(oc.iter_range(path, start, end)) == raw[start:end], (start, end)


def test_blocks_before_a_range_are_skipped_without_decoding_them(tmp_path):
    raw = os.urandom(64) * (oc.BLOCK // 64) * 3
    path = tmp_path / "object"
    with open(path, "wb") as out:
        oc.encode_stream(io.BytesIO(raw), len(raw), out, 1)
    with open(path, "r+b") as handle:  # ruin the body of the first frame: a skipped frame is never decoded
        first = oc._frame_span(handle, oc.HEADER_LEN)
        handle.seek(oc.HEADER_LEN + first[1] - 8)
        handle.write(b"\xff" * 4)
    assert b"".join(oc.iter_range(path, oc.BLOCK + 7, oc.BLOCK + 70)) == raw[oc.BLOCK + 7:oc.BLOCK + 70]


def test_an_object_written_as_one_frame_and_a_raw_one_still_give_ranges(tmp_path):
    import zstandard

    raw = os.urandom(1000) * 6000
    old = tmp_path / "old"
    old.write_bytes(oc.header(oc.CODEC_ZSTD, 1, len(raw)) + zstandard.ZstdCompressor().compress(raw))
    plain = tmp_path / "plain"
    plain.write_bytes(raw)
    stored = tmp_path / "stored"
    with open(stored, "wb") as out:
        oc.wrap_stored(io.BytesIO(raw), len(raw), out)
    for path in (old, plain, stored):
        assert b"".join(oc.iter_range(path, 5_000_000, 5_000_100)) == raw[5_000_000:5_000_100], path.name
    old.write_bytes(old.read_bytes()[:-50])
    with pytest.raises(oc.CodecError):
        b"".join(oc.iter_range(old, 0))


class Trickle(io.BytesIO):
    def read(self, size=-1):
        return super().read(min(size, 1000) if size >= 0 else size)


def test_short_reads_do_not_move_the_block_borders_and_threads_keep_the_order(tmp_path, monkeypatch):
    raw = os.urandom(1024) * (3 * oc.BLOCK // 1024 + 5)
    monkeypatch.setattr(oc, "THREADED_FROM", 1)
    monkeypatch.setattr(oc.os, "cpu_count", lambda: 2)
    path = tmp_path / "object"
    with open(path, "wb") as out:
        oc.encode_stream(Trickle(raw), len(raw), out, 2)
    assert b"".join(oc.iter_object(path)) == raw
    with open(tmp_path / "short", "wb") as out, pytest.raises(oc.CodecError, match="before its declared length"):
        oc.encode_stream(Trickle(raw), len(raw) + 1, out, 1)


def test_a_frame_that_does_not_say_its_size_is_not_skipped():
    import zstandard

    squeezer = zstandard.ZstdCompressor().compressobj()
    unsized = squeezer.compress(b"x" * 1000) + squeezer.flush()
    sized = zstandard.ZstdCompressor().compress(os.urandom(1000))
    assert oc._frame_span(io.BytesIO(sized), 0) == (1000, len(sized))
    for bad in (b"not a frame at all", unsized, sized[:8]):
        assert oc._frame_span(io.BytesIO(bad), 0) is None


def test_truncated_and_damaged_objects_are_said_to_be(tmp_path):
    raw = os.urandom(5000)
    stored = tmp_path / "stored"
    with open(stored, "wb") as out:
        oc.wrap_stored(io.BytesIO(raw), len(raw), out)
    stored.write_bytes(stored.read_bytes()[:-100])
    with pytest.raises(oc.CodecError, match="truncated"):
        b"".join(oc.iter_range(stored, 4000))
    damaged = tmp_path / "damaged"
    damaged.write_bytes(oc.header(oc.CODEC_ZSTD, 1, len(raw)) + b"not a frame at all, but long enough")
    with pytest.raises(oc.CodecError, match="damaged"):
        b"".join(oc.iter_range(damaged, 0))
