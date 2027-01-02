"""`av diff` in Lite: renames, stored bytes, reuse, changed tensors, text diffs and binary differences."""
from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest

from python.av_engine import artifactdiff


def safetensors(tensors: dict[str, tuple[str, list[int], bytes]]) -> bytes:
    header, data = {"__metadata__": {"note": "x"}}, b""
    for name, (dtype, shape, raw) in tensors.items():
        header[name] = {"dtype": dtype, "shape": shape, "data_offsets": [len(data), len(data) + len(raw)]}
        data += raw
    blob = json.dumps(header).encode()
    return struct.pack("<Q", len(blob)) + blob + data


def commit(repo: Path, av, files: dict[str, bytes | None], message: str) -> str:
    for name, content in files.items():
        if content is None:
            av("rm", name)
            continue
        (repo / name).write_bytes(content)
        av("add", name)
    return av.json("commit", "-m", message)["data"]["hash"]


@pytest.fixture
def history(repo, av):
    cfg = json.loads((repo / ".av" / "config").read_text())
    (repo / ".av" / "config").write_text(json.dumps({**cfg, "lfs_threshold_mb": 0}))  # everything is layer-split
    blob = bytes(range(256)) * 400
    first = commit(repo, av, {
        "model.safetensors": safetensors({"a": ("F32", [2], b"\1" * 8), "b": ("F32", [2], b"\2" * 8),
                                          "gone": ("F32", [1], b"\3" * 4)}),
        "train.py": b"lr = 1\nepochs = 2\n", "weights.bin": blob, "name.txt": b"same", "dropped.txt": b"x",
    }, "one")
    edited = bytearray(blob)
    edited[5000] ^= 1
    (repo / "name.txt").rename(repo / "renamed.txt")
    av("rm", "name.txt")
    second = commit(repo, av, {
        "model.safetensors": safetensors({"a": ("F32", [2], b"\1" * 8), "b": ("F16", [4], b"\4" * 8),
                                          "new": ("F32", [1], b"\5" * 4)}),
        "train.py": b"lr = 2\nepochs = 2", "weights.bin": bytes(edited), "renamed.txt": b"same", "dropped.txt": None,
        "fresh.txt": b"new",
    }, "two")
    return repo, first, second


def rows(data):
    return {r["path"]: r for r in data["artifacts"]}


def test_every_kind_of_change(history, av):
    repo, first, second = history
    data = av.json("diff", first, second)["data"]
    assert (data["base"], data["target"]) == (first, second)
    assert data["files"]["renamed"] == [{"from": "name.txt", "to": "renamed.txt"}]
    found = rows(data)
    assert {p: r["status"] for p, r in found.items()} == {
        "dropped.txt": "removed", "fresh.txt": "added", "model.safetensors": "modified",
        "renamed.txt": "renamed", "train.py": "modified", "weights.bin": "modified"}
    assert found["renamed.txt"]["stored_new_bytes"] == 0 and found["renamed.txt"]["renamed_from"] == "name.txt"
    tensors = found["model.safetensors"]["tensors"]
    assert [t["name"] for t in tensors["changed"]] == ["b"] and tensors["unchanged"] == 1
    assert (tensors["changed"][0]["dtype_before"], tensors["changed"][0]["dtype_after"]) == ("F32", "F16")
    assert tensors["changed"][0]["shape_after"] == [4] and tensors["changed_bytes"] == 8
    assert [t["name"] for t in tensors["added"]] == ["new"] and [t["name"] for t in tensors["removed"]] == ["gone"]
    assert found["model.safetensors"]["reused_units"] == 1
    assert "-lr = 1" in found["train.py"]["text_diff"] and "+lr = 2" in found["train.py"]["text_diff"]
    assert found["weights.bin"]["first_difference"] == 5000
    assert data["storage"]["stored_new_bytes"] >= len(b"new")
    assert data["storage"]["logical_delta"] == data["totals"]["bytes_after"] - data["totals"]["bytes_before"]
    text = av("diff", first, second).output
    for expected in ("renamed name.txt -> renamed.txt", "changed b  F32 [2] -> F16 [4]", "added   new  F32 [1]",
                     "removed gone  F32 [1]", "+lr = 2", "first differing byte: 5000", "new bytes"):
        assert expected in text, expected


def test_defaults_from_and_path_filter(history, av):
    repo, first, second = history
    assert av.json("diff")["data"]["base"] == first
    assert av.json("diff", first)["data"]["target"] == first and av.json("diff", first)["data"]["base"] is None
    assert av.json("diff", "--from", first)["data"]["target"] == second
    assert av.json("diff", second, "--from", first)["data"] == av.json("diff", first, second)["data"]
    only = av.json("diff", first, second, "--", "train.py", "missing")["data"]
    assert list(rows(only)) == ["train.py"]
    assert av.json("diff", "a", "b", "c", code=15)["error"]["code"] == "validation"
    assert av.json("diff", "a", "b", "--from", "c", code=15)["error"]["code"] == "validation"
    assert "unknown revision" in av.json("diff", "0" * 64, code=15)["error"]["message"]


def test_empty_repository(repo, av):
    assert av.json("diff")["data"]["artifacts"] == []


def test_sdk_compare_matches_the_cli(history, av, lite):
    import av_sdk

    repo, first, second = history
    with av_sdk.Repo(repo) as r:
        assert r.compare(first, second) == av.json("diff", first, second)["data"]
        assert list(rows(r.compare(paths=["train.py"]))) == ["train.py"]
        with pytest.raises(av_sdk.SDKError):
            r.compare("nope", second)


def test_unreadable_content_is_left_out(history, av, tmp_path, monkeypatch):
    repo, first, second = history
    for obj in (repo / ".av" / "objects").rglob("*"):
        if obj.is_file():
            obj.unlink()
    found = rows(av.json("diff", first, second)["data"])
    assert found["weights.bin"]["first_difference"] is None and "text_diff" not in found["train.py"]
    assert found["model.safetensors"]["tensors"]["changed"][0]["dtype_before"] is None


def test_helpers(tmp_path):
    def entry(data: bytes):
        import hashlib

        digest = hashlib.sha256(data).hexdigest()
        path = tmp_path / ".av" / "objects" / digest[:2] / digest[2:]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return {"hash": digest, "size": len(data)}

    assert artifactdiff.first_difference(tmp_path, entry(b"abc"), entry(b"abcdef")) == 3
    assert artifactdiff.first_difference(tmp_path, entry(b"abc"), entry(b"abc")) == 3
    assert artifactdiff._text(tmp_path, entry(b"\xff\xfe")) is None
    assert artifactdiff._text(tmp_path, entry(b"a\0b")) is None
    broken = entry(b"12345678not json")
    assert artifactdiff._header(tmp_path, {"layers": [{"name": "__header__", "hash": broken["hash"]}]}) == {}
    assert artifactdiff.tensor_changes(tmp_path, {"hash": "a"}, {"hash": "b"}) is None
