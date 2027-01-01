"""Tensors read by name are the same bytes the reference libraries read, and only the pieces they touch are fetched."""
from __future__ import annotations

import json
import struct

import pytest
from click.testing import CliRunner

from av_cli import main
from av_driver.data import changed, checkpoint_info, open_gguf, open_sharded, open_tensors, reuse
from av_driver.errors import DriverError
from av_sdk import storage

np = pytest.importorskip("numpy")
st = pytest.importorskip("safetensors.numpy")

ARRAYS = {
    "f16": np.arange(12, dtype=np.float16).reshape(3, 4),
    "f32": np.linspace(0, 1, 500, dtype=np.float32),
    "i64": np.arange(6, dtype=np.int64).reshape(2, 3),
    "empty": np.zeros((0, 4), dtype=np.float32),
    "scalar": np.array(7.5, dtype=np.float64),
}


def repository(tmp_path, monkeypatch, files: dict[str, bytes], threshold: int = 0):
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()

    def av(*args):
        result = runner.invoke(main.cli, list(args))
        assert result.exit_code == 0, (args, result.output, result.exception)

    av("init", "--mode", "local", "--yes", "--no-repl")
    config = tmp_path / ".av" / "config"
    config.write_text(json.dumps({**json.loads(config.read_text()), "lfs_threshold_mb": threshold}))
    for name, data in files.items():
        (tmp_path / name).write_bytes(data)
    av("add", ".")
    av("commit", "-m", "1", "--no-upload")
    repo = storage.open_repository(tmp_path)
    return repo, repo.resolve("HEAD")


class Reader:
    """Reads verified objects of the repository and records which pieces were touched."""

    def __init__(self, repo) -> None:
        self.objects, self.touched = repo.objects, set()

    def __call__(self, digest: str, size: int, offset: int, length: int) -> bytes:
        self.touched.add(digest)
        return b"".join(self.objects.read(digest, offset, offset + length))


@pytest.mark.parametrize("threshold", [0, 1000], ids=["layered", "whole"])
def test_safetensors_by_name_equals_the_library(tmp_path, monkeypatch, threshold):
    data = st.save(ARRAYS, metadata={"format": "np"})
    repo, snapshot = repository(tmp_path, monkeypatch, {"m.safetensors": data}, threshold)
    reader = Reader(repo)
    file = open_tensors(snapshot, "m.safetensors", reader)
    assert file.metadata == {"format": "np"} and set(file.tensors) == set(ARRAYS)
    reader.touched.clear()
    assert file.get_tensor("f32") == ARRAYS["f32"].tobytes()
    if threshold == 0:
        layers = {p.name: p.digest for p in snapshot.files["m.safetensors"].pieces}
        assert reader.touched == {layers["f32"]} and set(file.pieces_for("f3")) == {layers["f32"]}
    for name, array in ARRAYS.items():
        assert file.get_tensor(name) == array.tobytes() and file.info(name).shape == array.shape
    assert file.get_slice("f16", 1, 3) == ARRAYS["f16"][1:3].tobytes()
    assert file.get_slice("empty", 0, 0) == b""
    for bad in (lambda: file.info("nope"), lambda: file.get_slice("f16", 2, 9), lambda: file.get_slice("scalar", 0, 1),
                lambda: open_tensors(snapshot, "missing", reader)):
        with pytest.raises(DriverError):
            bad()


def raw(header: object, data: bytes = b"", length: int | None = None) -> bytes:
    text = header if isinstance(header, bytes) else json.dumps(header).encode()
    return struct.pack("<Q", len(text) if length is None else length) + text + data


def one(begin, end, shape=(2,), dtype="F32"):
    return {"dtype": dtype, "shape": list(shape), "data_offsets": [begin, end]}


HOSTILE = {
    "short": b"abc",
    "length": raw({}, length=1 << 60),
    "json": raw(b"{nope"),
    "list": raw([1]),
    "duplicate": raw(b'{"a":{"dtype":"U8","shape":[1],"data_offsets":[0,1]},"a":{"dtype":"U8","shape":[1],"data_offsets":[0,1]}}', b"x"),
    "outside": raw({"a": one(0, 8)}, b"1234"),
    "backwards": raw({"a": one(8, 0)}, b"12345678"),
    "length of shape": raw({"a": one(0, 4)}, b"12345678"),
    "overlap": raw({"a": one(0, 8), "b": one(4, 12)}, bytes(12)),
    "negative": raw({"a": one(0, 8, shape=(-2,))}, bytes(8)),
    "missing key": raw({"a": {"dtype": "F32"}}),
}


@pytest.mark.parametrize("case", sorted(HOSTILE))
def test_a_header_that_lies_is_refused(tmp_path, monkeypatch, case):
    repo, snapshot = repository(tmp_path, monkeypatch, {"m.safetensors": HOSTILE[case]}, 1000)
    with pytest.raises(DriverError) as failed:
        open_tensors(snapshot, "m.safetensors", Reader(repo))
    assert failed.value.reason == "integrity_failed"


def test_unknown_types_are_listed_but_not_decoded(tmp_path, monkeypatch):
    repo, snapshot = repository(tmp_path, monkeypatch, {"m.safetensors": raw({"a": one(0, 3, dtype="F4")}, b"abc")}, 1000)
    file = open_tensors(snapshot, "m.safetensors", Reader(repo))
    assert file.info("a").size == 3 and not file.info("a").exact
    with pytest.raises(DriverError):
        file.get_tensor("a")


@pytest.mark.parametrize("threshold", [0, 1000], ids=["layered", "whole"])
def test_gguf_by_name_equals_the_library(tmp_path, monkeypatch, threshold):
    gguf = pytest.importorskip("gguf")
    path = tmp_path.parent / f"{tmp_path.name}.gguf"
    writer = gguf.GGUFWriter(str(path), "llama")
    writer.add_tokenizer_model("gpt2")
    writer.add_token_list(["a" * 40] * 40000)  # a header longer than the first read of an unsplit file
    arrays = {"w": np.arange(64 * 3, dtype=np.float32).reshape(3, 64), "h": np.arange(5, dtype=np.float16)}
    for name, array in arrays.items():
        writer.add_tensor(name, array)
    quantized = np.arange(2 * 18, dtype=np.uint8).reshape(2, 18)
    writer.add_tensor("q", quantized, raw_dtype=gguf.GGMLQuantizationType.Q4_0)
    writer.write_header_to_file()
    writer.write_kv_data_to_file()
    writer.write_tensors_to_file()
    writer.close()
    repo, snapshot = repository(tmp_path, monkeypatch, {"m.gguf": path.read_bytes()}, threshold)
    file = open_gguf(snapshot, "m.gguf", Reader(repo))
    for name, array in {**arrays, "q": quantized}.items():
        assert file.get_tensor(name) == array.tobytes(), name
    assert file.info("w").dtype == "F32" and file.info("w").shape == (64, 3) and file.info("q").size == 36


@pytest.mark.parametrize("data", [b"GGUF" + bytes(10), b"not a model at all, not even close"])
def test_a_broken_gguf_is_refused(tmp_path, monkeypatch, data):
    repo, snapshot = repository(tmp_path, monkeypatch, {"m.gguf": data}, 1000)
    with pytest.raises(DriverError):
        open_gguf(snapshot, "m.gguf", Reader(repo))


def test_every_known_type_size_matches_the_library():
    constants = pytest.importorskip("gguf.constants")
    from av_engine import gguf_header

    theirs = {int(k): tuple(v) for k, v in constants.GGML_QUANT_SIZES.items()}
    assert {k: (block, size) for k, (_name, block, size) in gguf_header.TYPES.items()} == theirs


def test_sharded_models_and_their_broken_indexes(tmp_path, monkeypatch):
    a, b = st.save({"x": ARRAYS["f16"]}), st.save({"y": ARRAYS["i64"]})

    def index(weight_map) -> bytes:
        return json.dumps({"weight_map": weight_map}).encode()

    good = {"x": "one.safetensors", "y": "two.safetensors"}
    files = {"one.safetensors": a, "two.safetensors": b, "model.safetensors.index.json": index(good),
             "outside.safetensors.index.json": index({"x": "../one.safetensors"}),
             "wrong.safetensors.index.json": index({"z": "one.safetensors"}),
             "junk.safetensors.index.json": b"[1]", "plain.json": index(good)}
    repo, snapshot = repository(tmp_path, monkeypatch, files)
    model = open_sharded(snapshot, "model.safetensors.index.json", Reader(repo))
    assert model.get_tensor("x") == ARRAYS["f16"].tobytes() and model.get_tensor("y") == ARRAYS["i64"].tobytes()
    assert set(model.tensors) == {"x", "y"} and len(model.pieces_for("y")) == 1
    with pytest.raises(DriverError):
        model.get_tensor("nope")
    for bad in ("outside", "wrong", "junk"):
        with pytest.raises(DriverError):
            open_sharded(snapshot, f"{bad}.safetensors.index.json", Reader(repo))
    with pytest.raises(DriverError):
        open_sharded(snapshot, "plain.json", Reader(repo))


def test_checkpoint_facts_without_unpickling(tmp_path, monkeypatch):
    import io
    import pickle
    import zipfile

    class Boom:
        def __reduce__(self):
            return (eval, ("1/0",))  # unpickling this would raise: listing it must not

    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("ckpt/data.pkl", pickle.dumps({"layer.weight": Boom()}, protocol=4))
        archive.writestr("ckpt/data/0", b"w" * 100)
    older = io.BytesIO()
    with zipfile.ZipFile(older, "w") as archive:
        archive.writestr("data.pkl", pickle.dumps(Boom(), protocol=2))
    repo, snapshot = repository(tmp_path, monkeypatch, {"a.pt": packed.getvalue(), "b.pt": older.getvalue(), "old.pt": b"\x80\x02}q.",
                                                        "torn.pt": packed.getvalue()[:60]})
    info = checkpoint_info(snapshot, "a.pt", Reader(repo))
    assert info.format == "torch-zip" and ("ckpt/data/0", 100) in info.records
    assert "layer.weight" in info.names and "builtins.eval" in info.globals
    assert any(g.endswith(".eval") for g in checkpoint_info(snapshot, "b.pt", Reader(repo)).globals)
    assert checkpoint_info(snapshot, "old.pt", Reader(repo)).format == "legacy"
    with pytest.raises(DriverError):
        checkpoint_info(snapshot, "torn.pt", Reader(repo))


def test_reuse_between_versions(tmp_path, monkeypatch):
    repo, first = repository(tmp_path, monkeypatch, {"m.safetensors": st.save({"a": ARRAYS["f32"], "b": ARRAYS["f16"]})})
    (tmp_path / "m.safetensors").write_bytes(st.save({"a": ARRAYS["f32"], "b": ARRAYS["f16"] + 1}))
    (tmp_path / "new.bin").write_bytes(b"n" * 10)
    runner = CliRunner()
    for args in (["add", "."], ["commit", "-m", "2", "--no-upload"]):
        assert runner.invoke(main.cli, args).exit_code == 0
    second = repo.resolve("HEAD")
    found = changed(first, second)
    assert set(found) == {"m.safetensors", "new.bin"} and found["new.bin"].new_bytes == 10
    model = found["m.safetensors"]
    assert model.shared_bytes >= ARRAYS["f32"].nbytes and model.new_bytes == sum(model.new_pieces.values()) == ARRAYS["f16"].nbytes
    assert reuse(None, second.files["m.safetensors"]).shared_bytes == 0


def test_bf16_equals_the_library(tmp_path, monkeypatch):
    torch = pytest.importorskip("torch")
    library = pytest.importorskip("safetensors.torch")
    tensors = {"w": torch.arange(24, dtype=torch.bfloat16).reshape(4, 6) / 7, "one": torch.tensor(1.5, dtype=torch.bfloat16)}
    repo, snapshot = repository(tmp_path, monkeypatch, {"m.safetensors": library.save(tensors)})
    file = open_tensors(snapshot, "m.safetensors", Reader(repo))
    for name, tensor in tensors.items():
        assert file.info(name).dtype == "BF16" and file.get_tensor(name) == tensor.view(torch.int16).numpy().tobytes()
