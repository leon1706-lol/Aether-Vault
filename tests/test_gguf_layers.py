"""GGUF files are stored as a header piece and one piece per tensor that together are exactly the file."""
from __future__ import annotations

import hashlib
import json
import struct

import pytest
from click.testing import CliRunner

from av_cli import main

aether_core = pytest.importorskip("aether_core")

STRING, ARRAY, U32, U64 = 8, 9, 4, 10


def text(value: str) -> bytes:
    return struct.pack("<Q", len(value.encode())) + value.encode()


def gguf(tensors, *, alignment=32, version=3, keys=(), magic=b"GGUF", counts=None, trailing=b"") -> bytes:
    """`tensors`: (name, bytes) pairs laid out one after another, each on an alignment boundary."""
    entries = list(keys)
    if alignment != 32:
        entries.append((b"general.alignment", U32, struct.pack("<I", alignment)))
    header = magic + struct.pack("<I", version)
    header += struct.pack("<QQ", *(counts or (len(tensors), len(entries))))
    for key, kind, value in entries:
        header += text(key.decode()) + struct.pack("<I", kind) + value
    data, offset = b"", 0
    for name, payload in tensors:
        header += text(name) + struct.pack("<IQIQ", 1, len(payload), 24, offset)
        data += payload + b"\0" * (-len(payload) % alignment)
        offset = len(data)
    return header + b"\0" * (-len(header) % alignment) + data + trailing


KEYS = (
    (b"general.name", STRING, text("tiny")),
    (b"general.file_type", U32, struct.pack("<I", 1)),
    (b"tokens", ARRAY, struct.pack("<IQ", STRING, 3) + text("a") + text("bb") + text("")),
    (b"scores", ARRAY, struct.pack("<IQ", U64, 2) + struct.pack("<QQ", 1, 2)),
    (b"nested", ARRAY, struct.pack("<IQ", ARRAY, 1) + struct.pack("<IQ", U32, 1) + struct.pack("<I", 7)),
    (b"big", STRING, text("x" * 70000)),
)


def sample(**changes) -> bytes:
    return gguf([("blk.0.weight", bytes(range(256)) * 9), ("blk.0.bias", b"b" * 33), ("out", b"o" * 5000)], keys=KEYS, **changes)


@pytest.mark.parametrize("alignment", [8, 32, 4096])
def test_both_paths_cut_the_same_pieces_that_join_to_the_file(tmp_path, alignment):
    path = tmp_path / "m.gguf"
    data = sample(alignment=alignment)
    path.write_bytes(data)
    legacy = aether_core.split_and_hash_gguf(str(path))
    fused = aether_core.stage_gguf(str(path), str(tmp_path / "objects"), 1024)  # a small cap also streams to temp files
    assert [(p["name"], p["hash"], p["size"], p["offset"]) for p in legacy] == [
        (p["name"], p["hash"], p["size"], p["offset"]) for p in fused["parts"]]
    assert [p["name"] for p in legacy] == ["__header__", "blk.0.weight", "blk.0.bias", "out"]
    joined = b"".join((tmp_path / "objects" / p["hash"][:2] / p["hash"][2:]).read_bytes() for p in fused["parts"])
    assert joined == data and fused["whole_hash"] == hashlib.sha256(data).hexdigest()
    for part in legacy:
        piece = data[part["offset"]:part["offset"] + part["size"]]
        assert hashlib.sha256(piece).hexdigest() == part["hash"]


def bad_offset() -> bytes:
    data = bytearray(gguf([("a", b"1" * 64), ("b", b"2" * 64)]))
    at = data.index(struct.pack("<IQ", 24, 64)) + 4
    data[at:at + 8] = struct.pack("<Q", 1 << 63)
    return bytes(data)


HOSTILE = {
    "not gguf": sample(magic=b"GGML"),
    "old version": sample(version=1),
    "cut short": sample()[:200],
    "empty": b"",
    "tensor count": gguf([("a", b"x" * 32)], counts=(1 << 60, 0)),
    "key count": gguf([("a", b"x" * 32)], counts=(1, 1 << 60)),
    "array count": gguf([("a", b"x" * 32)], keys=((b"k", ARRAY, struct.pack("<IQ", U64, 1 << 61)),)),
    "string array count": gguf([("a", b"x" * 32)], keys=((b"k", ARRAY, struct.pack("<IQ", STRING, 1 << 61)),)),
    "value type": gguf([("a", b"x" * 32)], keys=((b"k", 99, b""),)),
    "element type": gguf([("a", b"x" * 32)], keys=((b"k", ARRAY, struct.pack("<IQ", 99, 1)),)),
    "deep arrays": gguf([("a", b"x" * 32)], keys=((b"k", ARRAY, struct.pack("<IQ", ARRAY, 1) * 8),)),
    "long key": gguf([("a", b"x" * 32)], keys=((b"k" * 70000, U32, b"\0\0\0\0"),)),
    "alignment": sample(alignment=24),
    "offset": bad_offset(),
    "same name": gguf([("a", b"1" * 32), ("a", b"2" * 32)]),
    "reserved name": gguf([("__header__", b"1" * 32)]),
    "same place": gguf([("a", b""), ("b", b"2" * 32)]),
    "no tensors": gguf([]),
    "dimensions": gguf([("a", b"x" * 32)]).replace(struct.pack("<IQI", 1, 32, 24), struct.pack("<IQI", 9, 32, 24)),
    "tensor type": gguf([("a", b"x" * 32)]).replace(struct.pack("<IQI", 1, 32, 24), struct.pack("<IQI", 1, 32, 4)),
}


@pytest.mark.parametrize("case", sorted(HOSTILE))
def test_a_file_that_does_not_describe_itself_is_refused_by_both_paths(tmp_path, case):
    path = tmp_path / "m.gguf"
    path.write_bytes(HOSTILE[case])
    with pytest.raises(RuntimeError):
        aether_core.split_and_hash_gguf(str(path))
    with pytest.raises(RuntimeError):
        aether_core.stage_gguf(str(path), str(tmp_path / "objects"))


@pytest.mark.parametrize("fused", ["1", "0"])
def test_commit_and_restore_a_gguf_and_a_broken_one(tmp_path, monkeypatch, fused):
    monkeypatch.setenv("AV_FUSED_STAGING", fused)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()

    def av(*args):
        result = runner.invoke(main.cli, list(args))
        assert result.exit_code == 0, (args, result.output, result.exception)

    av("init", "--mode", "local", "--yes", "--no-repl")
    config = tmp_path / ".av" / "config"
    config.write_text(json.dumps({**json.loads(config.read_text()), "lfs_threshold_mb": 0}))
    good, broken = sample(), HOSTILE["no tensors"] + b"?" * 100
    (tmp_path / "m.gguf").write_bytes(good)
    (tmp_path / "broken.gguf").write_bytes(broken)
    av("add", ".")
    av("commit", "-m", "1", "--no-upload")
    from av_engine import refs
    from av_engine.fsutil import find_commit_file

    tree = json.loads(find_commit_file(tmp_path, refs.resolve_rev(tmp_path, "HEAD")).read_text(encoding="utf-8"))["tree"]
    assert [p["name"] for p in tree["m.gguf"]["layers"]] == ["__header__", "blk.0.weight", "blk.0.bias", "out"]
    assert not tree["broken.gguf"].get("layers")
    (tmp_path / "m.gguf").unlink()
    (tmp_path / "broken.gguf").unlink()
    av("restore", "m.gguf", "broken.gguf")
    assert (tmp_path / "m.gguf").read_bytes() == good and (tmp_path / "broken.gguf").read_bytes() == broken
    av("fsck")


def test_header_reader_names_types_and_shapes():
    from av_engine import gguf_header

    data = sample()
    assert gguf_header.tensors(data[:data.index(bytes(range(256)))]) == {
        "blk.0.weight": ("I8", [2304]), "blk.0.bias": ("I8", [33]), "out": ("I8", [5000])}
    odd = gguf([("a", b"x" * 32)]).replace(struct.pack("<IQI", 1, 32, 24), struct.pack("<IQI", 1, 32, 99))
    assert gguf_header.tensors(odd) == {"a": ("type99", [32])}
    for name in ("not gguf", "old version", "cut short", "empty", "tensor count", "key count", "array count", "string array count",
                 "value type", "element type", "deep arrays", "dimensions"):
        with pytest.raises(ValueError):
            gguf_header.tensors(HOSTILE[name])


def test_diff_names_the_changed_gguf_tensor(tmp_path, monkeypatch):
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()

    def av(*args):
        result = runner.invoke(main.cli, list(args))
        assert result.exit_code == 0, (args, result.output, result.exception)
        return result.output

    av("init", "--mode", "local", "--yes", "--no-repl")
    config = tmp_path / ".av" / "config"
    config.write_text(json.dumps({**json.loads(config.read_text()), "lfs_threshold_mb": 0}))
    for payload in (b"1" * 64, b"2" * 64):
        (tmp_path / "m.gguf").write_bytes(gguf([("same", b"s" * 64), ("moved", payload)]))
        av("add", "m.gguf")
        av("commit", "-m", payload.decode(), "--no-upload")
    out = json.loads(av("--output", "json", "diff", "HEAD~1", "HEAD", "--content"))
    [entry] = [f for f in out["data"]["artifacts"] if f.get("tensors")]
    [row] = entry["tensors"]["changed"]
    assert (row["name"], row["dtype_after"], row["shape_after"]) == ("moved", "I8", [64]) and entry["tensors"]["unchanged"] == 1
