"""aether_core error and edge paths: malformed safetensors, missing files, metadata probes, backend forcing."""
import json
import struct

import pytest

aether_core = pytest.importorskip("aether_core")


def safetensors(tmp_path, header, data=b"", name="m.safetensors", length=None):
    raw = json.dumps(header).encode()
    path = tmp_path / name
    path.write_bytes(struct.pack("<Q", len(raw) if length is None else length) + raw + data)
    return str(path)


TENSOR = {"w": {"dtype": "U8", "shape": [4], "data_offsets": [0, 4]}}


def test_metadata_probes(tmp_path):
    f = tmp_path / "a.bin"
    f.write_bytes(b"abcd")
    meta = aether_core.get_file_metadata(str(f))
    assert meta["exists"] and meta["size"] == 4 and meta["mtime_ns"] != 0
    assert aether_core.compare_metadata(str(f), 4, meta["mtime_ns"])
    assert not aether_core.compare_metadata(str(f), 5, meta["mtime_ns"])
    assert not aether_core.compare_metadata(str(f), 4, meta["mtime_ns"] + 1)
    gone = str(tmp_path / "gone")
    assert aether_core.get_file_metadata(gone) == {"exists": False, "size": 0, "mtime_ns": 0}
    assert not aether_core.compare_metadata(gone, 0, 0)


@pytest.mark.parametrize("fn", ["split_and_hash_safetensors"])
def test_split_rejects_malformed_files(tmp_path, fn):
    call = getattr(aether_core, fn)
    with pytest.raises(RuntimeError, match="File not found"):
        call(str(tmp_path / "nope"))
    tiny = tmp_path / "tiny"
    tiny.write_bytes(b"123")
    with pytest.raises(RuntimeError, match="too small"):
        call(str(tiny))
    with pytest.raises(RuntimeError, match="exceeds file"):
        call(safetensors(tmp_path, {}, length=10**9))
    backwards = {"w": {"dtype": "U8", "shape": [1], "data_offsets": [4, 2]}}
    with pytest.raises(RuntimeError, match="end < start"):
        call(safetensors(tmp_path, backwards, b"abcd", "b.safetensors"))
    too_far = {"w": {"dtype": "U8", "shape": [1], "data_offsets": [0, 99]}}
    with pytest.raises(RuntimeError, match="exceed file size"):
        call(safetensors(tmp_path, too_far, b"abcd", "c.safetensors"))
    ok = call(safetensors(tmp_path, TENSOR, b"abcd", "d.safetensors"))
    assert [p["name"] for p in ok] == ["__header__", "w"]


def test_stage_safetensors_rejects_malformed_files(tmp_path):
    objects = str(tmp_path / "objects")
    with pytest.raises(RuntimeError):
        aether_core.stage_safetensors(str(tmp_path / "nope"), objects)
    tiny = tmp_path / "tiny"
    tiny.write_bytes(b"123")
    with pytest.raises(RuntimeError, match="too small"):
        aether_core.stage_safetensors(str(tiny), objects)
    with pytest.raises(RuntimeError, match="exceeds file"):
        aether_core.stage_safetensors(safetensors(tmp_path, {}, length=10**9), objects)
    backwards = {"w": {"dtype": "U8", "shape": [1], "data_offsets": [4, 2]}}
    with pytest.raises(RuntimeError, match="end < start"):
        aether_core.stage_safetensors(safetensors(tmp_path, backwards, b"abcd", "b.safetensors"), objects)
    too_far = {"w": {"dtype": "U8", "shape": [1], "data_offsets": [0, 99]}}
    with pytest.raises(RuntimeError, match="exceed file size"):
        aether_core.stage_safetensors(safetensors(tmp_path, too_far, b"abcd", "c.safetensors"), objects)


def test_stage_safetensors_streams_large_layers_and_dedups(tmp_path):
    objects = str(tmp_path / "objects")
    path = safetensors(tmp_path, {"w": {"dtype": "U8", "shape": [64], "data_offsets": [0, 64]}}, bytes(range(64)))
    first = aether_core.stage_safetensors(path, objects, 8)
    again = aether_core.stage_safetensors(path, objects, 8)
    assert first["bytes_written"] > 0 and again["bytes_written"] == 0
    assert [p["written"] for p in again["parts"]] == [False, False]


def test_hashing_functions_reject_missing_paths(tmp_path):
    gone = str(tmp_path / "gone")
    for call in (lambda: aether_core.hash_file(gone), lambda: aether_core.hash_file_tree(gone),
                 lambda: aether_core.chunk_and_hash_file(gone),
                 lambda: aether_core.stage_cdc(gone, str(tmp_path / "o")),
                 lambda: aether_core.hash_and_copy(gone, str(tmp_path / "d"))):
        with pytest.raises(Exception):
            call()


def test_forcing_an_unavailable_backend_falls_back(tmp_path):
    original = aether_core.hash_backend()
    try:
        for name in ("arm-sha2", "sha-ni", "scalar", "bogus", "auto"):
            aether_core.set_hash_backend(name)
            assert aether_core.hash_backend()
            assert aether_core.hash_bytes(b"abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    finally:
        aether_core.set_hash_backend(original if isinstance(original, str) else "auto")
