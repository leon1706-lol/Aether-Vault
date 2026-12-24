"""A version as Hugging Face, ComfyUI and Ollama expect it: the same bytes under their names."""
from __future__ import annotations

import hashlib
import json

import pytest

from av_driver.errors import DriverError
from av_driver.fs import layouts
from av_sdk import storage


def entry(path: str, content: bytes) -> storage.FileEntry:
    digest = hashlib.sha256(content).hexdigest()
    return storage.FileEntry(path, len(content), digest, "model", "whole", (storage.Piece(digest, 0, len(content)),))


def snapshot(*files: tuple[str, bytes]) -> storage.Snapshot:
    return storage.Snapshot("c" * 64, "main", 1.0, {path: entry(path, content) for path, content in files})


def test_hugging_face_gets_the_cache_structure_and_the_ref_file():
    version = snapshot(("config.json", b"{}"), ("model.safetensors", b"m"))
    got = layouts.arrange(version, "huggingface", "my repo", "/mnt/x")
    base = "hub/models--local--my-repo"
    assert sorted(got.snapshot.files) == [f"{base}/refs/main", f"{base}/snapshots/{'c' * 64}/config.json",
                                          f"{base}/snapshots/{'c' * 64}/model.safetensors"]
    assert got.made[got.snapshot.files[f"{base}/refs/main"].pieces[0].digest] == ("c" * 64).encode()
    assert got.snapshot.files[f"{base}/snapshots/{'c' * 64}/model.safetensors"].pieces == version.files["model.safetensors"].pieces
    named = layouts.arrange(version, "huggingface", "org--model", "/mnt/x")
    assert f"hub/models--org--model/refs/main" in named.snapshot.files


def test_comfyui_gets_model_folders_and_its_paths_file(tmp_path):
    got = layouts.arrange(snapshot(("loras/a.safetensors", b"a"), ("big.ckpt", b"b"), ("notes.txt", b"n")), "comfyui", "x", str(tmp_path))
    files = got.snapshot.files
    assert sorted(files) == ["extra_model_paths.yaml", "models/checkpoints/big.ckpt", "models/loras/a.safetensors"]
    text = got.made[files["extra_model_paths.yaml"].pieces[0].digest].decode()
    assert f'base_path: "{tmp_path.as_posix()}/models"' in text and "  checkpoints: checkpoints/\n" in text and "  loras: loras/\n" in text
    yaml = pytest.importorskip("yaml")
    assert yaml.safe_load(text)["av_driver"]["loras"] == "loras/"


def test_ollama_gets_a_manifest_and_blobs_named_by_the_files_hash():
    got = layouts.arrange(snapshot(("llama.gguf", b"GGUF-1"), ("readme.md", b"r")), "ollama", "My Llama", "/m")
    files = got.snapshot.files
    manifest_path = "manifests/registry.ollama.ai/library/my-llama/latest"
    manifest = json.loads(got.made[files[manifest_path].pieces[0].digest])
    layer = manifest["layers"][0]
    assert layer["digest"] == f"sha256:{hashlib.sha256(b'GGUF-1').hexdigest()}" and layer["size"] == 6
    assert f"blobs/sha256-{layer['digest'][7:]}" in files and f"blobs/sha256-{manifest['config']['digest'][7:]}" in files
    assert len(files) == 3
    two = layouts.arrange(snapshot(("a/M.gguf", b"1"), ("b/m.gguf", b"2")), "ollama", "n", "/m")
    assert sorted(p.rsplit("/", 1)[1] for p in two.snapshot.files if p.startswith("manifests")) == ["m", "m-2"]


@pytest.mark.parametrize("layout,files,why", [
    ("ollama", [("a.txt", b"a")], "no file"), ("comfyui", [("a.txt", b"a")], "no file"), ("tensorflow", [("a", b"a")], "no layout"),
    ("comfyui", [("vae/a.pt", b"1"), ("models/vae/a.pt", b"2")], "two files")])
def test_what_cannot_be_shown_is_refused(layout, files, why):
    with pytest.raises(DriverError, match=why):
        layouts.arrange(snapshot(*files), layout, "n", "/m")


def test_a_mounted_layout_serves_the_files_and_the_made_ones(tmp_path, monkeypatch):
    from click.testing import CliRunner

    from av_cli.main import cli
    from av_driver.fs import manager as manager_mod
    from tests.driver.filesystem.test_manager import FakeAdapter

    monkeypatch.setenv("AV_NO_DAEMON", "1")
    root = tmp_path / "repo"
    root.mkdir()
    monkeypatch.chdir(root)
    weights = b"weights" * 1000
    (root / "m.safetensors.txt").write_bytes(b"x")
    (root / "w.ckpt").write_bytes(weights)
    for args in (["init", "--mode", "local", "--yes", "--no-repl"], ["add", "."], ["commit", "-m", "1", "--no-upload"]):
        assert CliRunner().invoke(cli, args).exit_code == 0, args

    adapter = FakeAdapter()
    mounts = manager_mod.MountManager(adapter, wait=5)

    def mount(name, **extra):
        point = tmp_path / name
        point.mkdir()
        return mounts.mount({"path": str(point), "repo": {"kind": "local", "root": str(root)}, "name": name, **extra})

    record = mount("hf", layout="huggingface", layout_name="org--model")
    host = adapter.hosts[record["path"]]

    def read(*parts):
        ino = 1
        for part in parts:
            ino = host.lookup(ino, part)
        handle = host.open(ino)
        try:
            return host.read(handle, 0, 1 << 20)
        finally:
            host.release(handle)

    assert record["layout"] == "huggingface"
    assert read("hub", "models--org--model", "refs", "main") == record["commit"].encode()
    assert read("hub", "models--org--model", "snapshots", record["commit"], "w.ckpt") == weights
    mounts.unmount("hf")

    record = mount("comfy", layout="comfyui", mode="overlay")
    with pytest.raises(DriverError, match="cannot be committed"):
        mounts.commit("comfy", "no")
    mounts.unmount("comfy")
    for bad in ({"all_versions": True}, {"checkpoints": "b"}):
        with pytest.raises(DriverError, match="shows one version"):
            mount(f"bad{len(bad)}{next(iter(bad))}", layout="comfyui", **bad)


def test_the_hugging_face_library_finds_files_in_the_layout(tmp_path):
    hub = pytest.importorskip("huggingface_hub")
    version = snapshot(("config.json", b'{"a":1}'), ("sub/w.bin", b"weights"))
    contents = {"config.json": b'{"a":1}', "sub/w.bin": b"weights"}
    got = layouts.arrange(version, "huggingface", "org--model", str(tmp_path))
    for path, item in got.snapshot.files.items():  # written out as a mount would show them, without symbolic links
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        digest = item.pieces[0].digest
        target.write_bytes(got.made[digest] if digest in got.made else
                           next(c for c in contents.values() if hashlib.sha256(c).hexdigest() == digest))
    for name, content in contents.items():
        found = hub.hf_hub_download("org/model", name, cache_dir=str(tmp_path / "hub"), local_files_only=True)
        assert open(found, "rb").read() == content
    whole = hub.snapshot_download("org/model", cache_dir=str(tmp_path / "hub"), local_files_only=True)
    assert whole.endswith("c" * 64)
