"""The C++ cores shared with the native launcher behave like the Python code they stand for."""
from __future__ import annotations

import hashlib
import json
import math
import zlib

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from python.av_cli import core
from python.av_core.relpath import rel_path_problem

native = core._get_aether_core()
pytestmark = pytest.mark.skipif(native is None or not hasattr(native, "assemble_file"),
                                reason="aether_core is not built with the materializer")

PARTS = st.sampled_from(["a", "b c", "..", ".", "", ".av", ".AV", "con", "Con.txt", "com7", "lpt0", "x.", "x ", "a:b",
                         "q?", "é" * 130, "é" * 127, "n" * 255, "n" * 256, "\x07", "a\\b", "C:", "~", "\x7f"])


@settings(max_examples=1500, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(PARTS, min_size=1, max_size=6).map("/".join) | st.text(max_size=40), st.booleans())
def test_path_rules_agree(rel, windows):
    try:
        rel.encode("utf-8")
    except UnicodeEncodeError:
        return  # a lone surrogate cannot cross into C++; Python refuses or accepts it on its own
    assert bool(native.rel_path_problem(rel, windows)) == (rel_path_problem(rel, windows=windows) is not None)


def test_path_length_and_depth_limits_agree():
    for rel in ("a/" * 63 + "a", "a/" * 64 + "a", "é" * 4096, "a" * 4097, "/a", "d:x"):
        assert bool(native.rel_path_problem(rel, False)) == (rel_path_problem(rel, windows=False) is not None), rel


def store(root, data: bytes) -> str:
    digest = hashlib.sha256(data).hexdigest()
    path = root / "objects" / digest[:2] / digest[2:]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return digest


def build(tmp_path, rel, digest, pieces=()):
    native.assemble_file(str(tmp_path / "objects"), str(tmp_path / "tree"), rel, digest, list(pieces))


@pytest.fixture
def tree(tmp_path):
    (tmp_path / "tree").mkdir()
    return tmp_path


def test_a_whole_object_and_pieces_are_written(tree):
    whole = store(tree, b"abcdef")
    build(tree, "d/e/one.bin", whole)
    assert (tree / "tree" / "d" / "e" / "one.bin").read_bytes() == b"abcdef"
    pieces = [(store(tree, b"abc"), 3, 0), (store(tree, b"def"), -1, -1)]
    build(tree, "d/e/one.bin", whole, pieces)
    assert (tree / "tree" / "d" / "e" / "one.bin").read_bytes() == b"abcdef"
    assert list((tree / "tree").rglob(".av-restore-*")) == []


@pytest.mark.parametrize("case", ["unsafe", "bad id", "missing", "damaged", "wrong size", "wrong offset", "wrong whole",
                                  "file in the way", "directory in the way"])
def test_a_refusal_leaves_the_tree_as_it_was(tree, case):
    good, other = store(tree, b"new content"), store(tree, b"other")
    target = tree / "tree" / "f.txt"
    target.write_bytes(b"old")
    rel, digest, pieces = "f.txt", good, []
    if case == "unsafe":
        rel = "../escape"
    elif case == "bad id":
        digest = "../../x"
    elif case == "missing":
        digest = "0" * 64
    elif case == "damaged":
        (tree / "objects" / good[:2] / good[2:]).write_bytes(b"tampered")
    elif case == "wrong size":
        pieces = [(good, 3, -1)]
    elif case == "wrong offset":
        pieces = [(good, -1, 5)]
    elif case == "wrong whole":
        pieces = [(other, -1, -1)]
    elif case == "file in the way":
        rel = "f.txt/inside"
    else:
        (tree / "tree" / "sub").mkdir()
        rel = "sub"
    with pytest.raises((RuntimeError, OSError)):
        build(tree, rel, digest, pieces)
    assert target.read_bytes() == b"old" and not (tree / "escape").exists()
    assert list((tree / "tree").rglob(".av-restore-*")) == []


def test_links_are_never_followed(tree):
    outside = tree / "outside"
    outside.mkdir()
    (outside / "victim").write_bytes(b"old")
    try:
        (tree / "tree" / "link").symlink_to(outside, target_is_directory=True)
        (tree / "tree" / "file-link").symlink_to(outside / "victim")
    except OSError:
        pytest.skip("this account may not create symlinks")
    digest = store(tree, b"new")
    for rel in ("link/victim", "file-link"):
        with pytest.raises(RuntimeError, match="link"):
            build(tree, rel, digest)
    assert (outside / "victim").read_bytes() == b"old"


SCALARS = st.none() | st.booleans() | st.integers(-(2**63), 2**63 - 1) | st.floats(allow_nan=False, allow_infinity=False) \
    | st.text(st.characters(exclude_categories=["Cs"]), max_size=20)
DOCUMENTS = st.recursive(SCALARS, lambda children: st.lists(children, max_size=4)
                         | st.dictionaries(st.text(st.characters(exclude_categories=["Cs"]), max_size=8), children,
                                           max_size=4), max_leaves=20)
STYLES = {"compact": {"separators": (",", ":")}, "spaced": {}, "indent": {"indent": 2}}


@settings(max_examples=1500, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(DOCUMENTS, st.sampled_from(sorted(STYLES)))
def test_the_native_json_writer_is_json_dumps(document, style):
    text = json.dumps(document)
    assert native.json_dumps(text, style) == json.dumps(json.loads(text), **STYLES[style])


@pytest.mark.parametrize("value", [0.0, -0.0, 1.0, 1e16, 1e15, 1e-4, 1e-5, 5e-324, 1.7976931348623157e308, 0.1 + 0.2,
                                   123456.789, -2.5e-7, 100.0])
def test_float_text_matches_at_the_edges(value):
    assert native.json_dumps(json.dumps([value]), "compact") == json.dumps([value], separators=(",", ":"))


@settings(max_examples=600, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.binary(max_size=3000).map(lambda b: b * 3) | st.binary(max_size=200), st.sampled_from([0, 1, 6, 9]),
       st.sampled_from([zlib.Z_DEFAULT_STRATEGY, zlib.Z_FIXED, zlib.Z_HUFFMAN_ONLY, zlib.Z_RLE]))
def test_the_native_decompressor_reads_what_zlib_writes(data, level, strategy):
    packer = zlib.compressobj(level, zlib.DEFLATED, 15, 8, strategy)
    packed = packer.compress(data) + packer.flush()
    assert native.zlib_inflate(packed, len(data)) == data
    if data:
        with pytest.raises(RuntimeError, match="too large"):
            native.zlib_inflate(packed, len(data) - 1)


@settings(max_examples=1500, deadline=None)
@given(st.data())
def test_the_native_decompressor_never_accepts_what_zlib_refuses(data):
    original = data.draw(st.binary(min_size=1, max_size=400))
    packed = bytearray(zlib.compress(original * data.draw(st.integers(1, 4)), data.draw(st.sampled_from([0, 1, 9]))))
    for _ in range(data.draw(st.integers(1, 3))):
        where = data.draw(st.integers(0, len(packed) - 1))
        action = data.draw(st.sampled_from(["flip", "cut", "insert"]))
        if action == "flip":
            packed[where] ^= 1 << data.draw(st.integers(0, 7))
        elif action == "cut":
            del packed[where:]
        else:
            packed.insert(where, data.draw(st.integers(0, 255)))
        if not packed:
            break
    try:
        ours = native.zlib_inflate(bytes(packed), 1 << 20)
    except RuntimeError:
        return
    assert zlib.decompress(bytes(packed)) == ours


def _stream(bits):
    """A zlib stream around the given deflate bits, with the checksum of empty output."""
    packed = bytes(sum(bit << i for i, bit in enumerate(bits[at:at + 8])) for at in range(0, len(bits), 8))
    return b"\x78\x01" + packed + (1).to_bytes(4, "big")


def _number(value, width):
    return [(value >> i) & 1 for i in range(width)]


def _length_code(wanted, count=16):
    """The header lines for the code that codes the code lengths: `wanted` maps a symbol to its length."""
    order = [16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15]
    return _number(count - 4, 4) + [bit for symbol in order[:count] for bit in _number(wanted.get(symbol, 0), 3)]


def _zeros(count):
    return [0] + _number(count - 11, 7)  # symbol 18, here always the one-bit code


def _refused_by_both(packed, ours):
    with pytest.raises(zlib.error):
        zlib.decompress(packed)
    with pytest.raises(RuntimeError, match=ours):
        native.zlib_inflate(packed, 1 << 20)


def test_a_window_above_32_kb_is_refused():
    body = zlib.compress(b"vault")[2:]
    flags = next(f for f in range(32) if (0x8800 + f) % 31 == 0)
    _refused_by_both(bytes([0x88, flags]) + body, "not a zlib stream")


def test_incomplete_codes_are_refused():
    # a last, dynamic block: 257 literal codes, 1 distance code
    start = [1] + _number(2, 2) + _number(0, 5) + _number(0, 5)
    # the code for the code lengths is itself incomplete
    _refused_by_both(_stream(start + _length_code({2: 2})), "incomplete code")
    # it is complete (18: "0", 0: "10", 2: "11"), but the literals get only two codes of two bits
    literals = [1, 1] + _zeros(138) + _zeros(117) + [1, 1] + [1, 0]
    _refused_by_both(_stream(start + _length_code({18: 1, 0: 2, 2: 2}) + literals), "incomplete code")


def test_the_unused_half_of_a_lone_code_is_refused():
    # end-of-block is the only literal, with one bit; there is no distance code
    start = [1] + _number(2, 2) + _number(0, 5) + _number(0, 5)
    lengths = _zeros(138) + _zeros(118) + [1, 1] + [1, 0]
    _refused_by_both(_stream(start + _length_code({18: 1, 0: 2, 1: 2}, count=18) + lengths + [1] * 16), "bad code")


def test_every_power_of_two_and_its_neighbours_print_alike():
    values = []
    for exponent in range(-1074, 1024):
        value = math.ldexp(1.0, exponent)
        values += [value, math.nextafter(value, 0.0), math.nextafter(value, math.inf), -value]
    values = [v for v in values if math.isfinite(v)]
    assert native.json_dumps(json.dumps(values), "compact") == json.dumps(values, separators=(",", ":"))
