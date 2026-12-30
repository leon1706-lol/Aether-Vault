"""Ollama, LM Studio and ComfyUI folders built the way the apps lay them out; a real Ollama store when
AV_TEST_OLLAMA_MODELS names one."""
import hashlib
import json
import os
import struct

import pytest

from av_integrations import adapters
from av_integrations.adapters.modelapps import ComfyUiSource, DownloadsSource, LmStudioSource, OllamaSource
from av_plugin_sdk.errors import Damaged, NotFound
from av_plugin_sdk.testing import SourceConformance
from av_plugin_sdk.types import FileItem, Scope
from golden_case import Golden


def gguf():
    name = b"w"
    header = b"GGUF" + struct.pack("<IQQ", 3, 1, 0) + struct.pack("<Q", len(name)) + name + struct.pack("<IQIQ", 1, 8, 24, 0)
    return header + b"\0" * (-len(header) % 32) + b"\x01" * 8


def ollama_store(root, models):
    """`models`: {path below manifests: [(layer kind, bytes)]}."""
    (root / "blobs").mkdir(parents=True)
    for name, layers in models.items():
        entries = []
        for kind, data in [("config", b'{"family":"x"}')] + layers:
            digest = hashlib.sha256(data).hexdigest()
            (root / "blobs" / f"sha256-{digest}").write_bytes(data)
            entries.append({"mediaType": f"application/vnd.ollama.image.{kind}", "digest": f"sha256:{digest}",
                            "size": len(data)})
        path = root / "manifests" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"schemaVersion": 2, "config": entries[0], "layers": entries[1:]}), encoding="utf-8")
    return root


@pytest.fixture
def store(tmp_path):
    root = ollama_store(tmp_path / "ollama", {
        "registry.ollama.ai/library/tiny/latest": [("model", gguf()), ("template", b"{{ .Prompt }}"), ("license", b"MIT"),
                                                   ("license", b"Apache"), ("", b"odd")],
        "registry.ollama.ai/ann/own/v1": [("model", gguf())],
        "hf.co/org/repo/q4": [("model", gguf())],
    })
    (root / "manifests" / "stray").write_text("x", encoding="utf-8")
    return root


class TestOllama(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def _sample(self, store):
        self.where = str(store)

    def make_source(self, context):
        return OllamaSource(context)

    def location(self):
        return self.where


def test_ollama_names_files_and_missing_blobs(store):
    source = OllamaSource()
    seen = source.inspect(str(store), Scope())
    assert set(seen.refs) == {"tags/tiny:latest", "tags/ann/own:v1", "tags/hf.co/org/repo:q4"} and seen.warnings == ()
    files = {item.path: item for item in source.files("tiny:latest")}
    assert set(files) == {"manifest.json", "config.json", "model.gguf", "template.txt", "license.txt", "license-2.txt",
                          "layer-other"}
    assert source.open(files["license-2.txt"], 1).read() == b"pache"
    assert [r.id for r in source.revisions(Scope(select=("tiny:*",)))] == ["tiny:latest"]
    every = [r.id for r in source.revisions(Scope())]
    assert [r.id for r in source.revisions(Scope(), after=every[0])] == every[1:]
    (store / "blobs" / ("sha256-" + hashlib.sha256(b"MIT").hexdigest())).unlink()
    assert [w.code for w in source.inspect(str(store), Scope()).warnings] == ["missing-blob"]
    assert "license.txt" not in {i.path for i in source.files("tiny:latest")}
    with pytest.raises(NotFound, match="is not there"):
        list(source.files("gone:latest"))
    with pytest.raises(NotFound, match="not in the store"):
        source.open(FileItem("x", 1, key="manifest:../../x"))
    with pytest.raises(NotFound, match="not in the store"):
        source.open(FileItem("x", 1, key="blob:" + "0" * 64))


def test_the_newer_manifest_folder_of_links(tmp_path):
    root = ollama_store(tmp_path / "v2", {"registry.ollama.ai/library/tiny/latest": [("model", gguf())]})
    old = root / "manifests" / "registry.ollama.ai" / "library" / "tiny" / "latest"
    body = old.read_bytes()
    blob = root / "blobs" / f"sha256-{hashlib.sha256(body).hexdigest()}"
    blob.write_bytes(body)
    new = root / "manifests-v2" / "ollama.com" / "library" / "tiny" / "latest"
    new.parent.mkdir(parents=True)
    try:
        os.symlink(blob, new)
    except OSError:
        new.write_bytes(body)  # Windows without the right to link
    for source_dir in (True, False):
        source = OllamaSource()
        assert source.inspect(str(root), Scope()).refs == ("tags/tiny:latest",)
        files = {i.path: i for i in source.files("tiny:latest")}
        assert source.open(files["manifest.json"]).read() == body and source.open(files["model.gguf"]).read() == gguf()
        if source_dir:
            old.unlink()


def test_what_is_not_an_ollama_store_or_a_sound_manifest(tmp_path, store):
    assert OllamaSource().detect(str(tmp_path / "none")) is None
    with pytest.raises(NotFound, match="not an Ollama"):
        OllamaSource().inspect(str(tmp_path), Scope())
    manifest = store / "manifests" / "registry.ollama.ai" / "library" / "tiny" / "latest"
    manifest.write_text("[1]", encoding="utf-8")
    with pytest.raises(Damaged, match="not a JSON object"):
        OllamaSource().inspect(str(store), Scope())
    manifest.write_text(json.dumps({"layers": [{"digest": "sha256:../x"}]}), encoding="utf-8")
    with pytest.raises(Damaged, match="not a digest"):
        OllamaSource().inspect(str(store), Scope())


@pytest.fixture
def lmstudio(tmp_path):
    root = tmp_path / ".lmstudio" / "models"
    (root / "pub" / "tiny").mkdir(parents=True)
    (root / "pub" / "tiny" / "tiny.gguf").write_bytes(gguf())
    (root / "pub" / "tiny" / "bad.gguf").write_bytes(b"nonsense")
    (root / "pub" / "tiny" / "notes.txt").write_text("n", encoding="utf-8")
    return root


class TestLmStudio(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def _sample(self, lmstudio):
        self.where = str(lmstudio)

    def make_source(self, context):
        return LmStudioSource(context)

    def location(self):
        return self.where


def test_lmstudio_models(lmstudio, tmp_path):
    source = LmStudioSource()
    assert source.inspect(str(lmstudio), Scope()).platform == "lmstudio" and source.detect(str(lmstudio)).confidence == "exact"
    [revision] = source.revisions(Scope())
    models = revision.extra["models"]
    assert models["pub/tiny/tiny.gguf"] == {"publisher": "pub", "model": "tiny", "tensors": 1}
    assert models["pub/tiny/bad.gguf"]["unreadable_header"]
    other = tmp_path / "elsewhere" / "a" / "b"
    other.mkdir(parents=True)
    (other / "m.gguf").write_bytes(gguf())
    assert LmStudioSource().detect(str(tmp_path / "elsewhere")).confidence == "likely"
    assert LmStudioSource().detect(str(tmp_path / "none")) is None


@pytest.fixture
def comfy(tmp_path):
    root = tmp_path / "ComfyUI"
    for kind, name in (("checkpoints", "base.safetensors"), ("loras", "style.safetensors")):
        (root / "models" / kind).mkdir(parents=True)
        (root / "models" / kind / name).write_bytes(b"weights " + name.encode())
    (root / "user" / "default" / "workflows").mkdir(parents=True)
    (root / "user" / "default" / "workflows" / "draw.json").write_text(
        json.dumps({"nodes": [{"widgets_values": ["base.safetensors", "sub\\style.safetensors"]}]}), encoding="utf-8")
    (root / "output").mkdir()
    (root / "output" / "image.png").write_bytes(b"png")
    (root / "main.py").write_text("x", encoding="utf-8")
    return root


class TestComfy(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def _sample(self, comfy):
        self.where = str(comfy)

    def make_source(self, context):
        return ComfyUiSource(context)

    def location(self):
        return self.where


def test_comfyui_takes_models_and_workflows_only(comfy, tmp_path):
    source = ComfyUiSource()
    seen = source.inspect(str(comfy), Scope())
    assert seen.platform == "comfyui" and seen.files == 3
    [revision] = source.revisions(Scope())
    assert revision.extra["kinds"] == {"checkpoints": 1, "loras": 1}
    assert revision.extra["workflows"] == {"user/default/workflows/draw.json": [
        "models/checkpoints/base.safetensors", "models/loras/style.safetensors"]}
    assert {i.path for i in source.files(revision.id)} == {
        "models/checkpoints/base.safetensors", "models/loras/style.safetensors", "user/default/workflows/draw.json"}
    assert ComfyUiSource().detect(str(tmp_path)) is None
    assert adapters.create("comfyui").detect(str(comfy)).platform == "comfyui"


@pytest.mark.parametrize("where", ["torch/hub/checkpoints", "torch/hub", ".keras/models", ".keras"])
def test_download_folders(tmp_path, where):
    root = tmp_path / where
    root.mkdir(parents=True)
    (root / "resnet18-f37072fd.pth").write_bytes(b"weights")
    (root / "vgg16_weights.h5").write_bytes(b"h5")
    source = adapters.create("downloads")
    assert source.detect(str(root)).platform == "downloads"
    seen = source.inspect(str(root), Scope())
    assert seen.platform == "downloads" and seen.files == 2
    [revision] = source.revisions(Scope())
    assert revision.extra["downloads"] == {"resnet18-f37072fd.pth": {"sha256_prefix": "f37072fd"}}


def test_other_folders_are_not_download_folders(tmp_path):
    assert DownloadsSource().detect(str(tmp_path)) is None
    assert DownloadsSource().detect(str(tmp_path / "missing")) is None


def test_against_a_real_ollama_store():
    where = os.environ.get("AV_TEST_OLLAMA_MODELS")
    if not where:
        pytest.skip("AV_TEST_OLLAMA_MODELS is not set")
    source = OllamaSource()
    seen = source.inspect(where, Scope())
    assert seen.revisions >= 1 and seen.warnings == ()
    for revision in source.revisions(Scope()):
        for item in source.files(revision.id):
            if item.hashes:
                with source.open(item) as data:
                    assert hashlib.file_digest(data, "sha256").hexdigest() == item.hashes["sha256"]


def test_a_list_of_manifests_brings_every_engine_s_weights(tmp_path):
    root = ollama_store(tmp_path / "ollama", {"registry.ollama.ai/library/tiny/latest": [("model", gguf())]})
    tag = root / "manifests" / "registry.ollama.ai" / "library" / "tiny" / "latest"
    single = json.loads(tag.read_text(encoding="utf-8"))
    other = json.dumps(single).encode()
    digest = hashlib.sha256(other).hexdigest()
    (root / "blobs" / f"sha256-{digest}").write_bytes(other)
    children = [{**single, "runner": "ggml"}, {"digest": f"sha256:{digest}", "runner": "mlx"},
                {"digest": f"sha256:{digest}"}, {"digest": "sha256:" + "0" * 64, "runner": "gone"}]
    tag.write_text(json.dumps({"schemaVersion": 2, "manifests": children}), encoding="utf-8")
    # the newer tree writes a port in a host name as %3A, which a Windows file name can hold
    v2 = root / "manifests-v2" / "host%3A5000" / "ann" / "own" / "v1"
    v2.parent.mkdir(parents=True)
    v2.write_text(json.dumps(single), encoding="utf-8")
    source = OllamaSource()
    seen = source.inspect(str(root), Scope())
    assert set(seen.refs) == {"tags/tiny:latest", "tags/host:5000/ann/own:v1"}
    assert [w.code for w in seen.warnings] == ["missing-blob"]
    files = {item.path for item in source.files("tiny:latest")}
    assert {"ggml/model.gguf", "mlx/model.gguf", "variant-3/model.gguf", "manifest.json"} <= files
