"""`scripts/driver_apps_check.py`: the layouts are written from a real version; the apps are stood in here (the weekly job asks
the real ones)."""
from __future__ import annotations

import io
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import driver_apps_check as apps  # noqa: E402


@pytest.fixture(scope="module")
def version(tmp_path_factory):
    base = tmp_path_factory.mktemp("apps")
    return base, apps.make_version(base / "repo")


def test_each_layout_is_written_out_as_the_mount_shows_it(version):
    base, snapshot = version
    apps.write_out(base / "repo", snapshot, "huggingface", base / "hf")
    assert list((base / "hf" / "hub" / "models--org--tiny" / "snapshots").glob("*/config.json"))
    apps.write_out(base / "repo", snapshot, "comfyui", base / "comfy")
    assert (base / "comfy" / "extra_model_paths.yaml").is_file()
    apps.write_out(base / "repo", snapshot, "ollama", base / "ollama")
    assert list((base / "ollama" / "manifests").rglob("latest"))


def fake_hub(monkeypatch, found: str):
    module = types.ModuleType("huggingface_hub")
    module.__version__ = "9.9"
    module.scan_cache_dir = lambda folder: types.SimpleNamespace(repos=[types.SimpleNamespace(repo_id="org/tiny")])
    module.try_to_load_from_cache = lambda repo, name, cache_dir: found
    monkeypatch.setitem(sys.modules, "huggingface_hub", module)


def test_hugging_face_must_find_the_model_and_its_file(tmp_path, monkeypatch):
    config = tmp_path / "config.json"
    config.write_text('{"model_type": "bert"}')
    fake_hub(monkeypatch, str(config))
    assert apps.huggingface(tmp_path, None) == "huggingface_hub 9.9"
    fake_hub(monkeypatch, "")
    with pytest.raises(AssertionError, match="config.json was not found"):
        apps.huggingface(tmp_path, None)


def test_ollama_is_asked_until_it_listens_and_is_removed_afterwards(tmp_path, monkeypatch):
    calls, lists = [], [1, 1, 0]

    def run(command, **options):
        calls.append(command[1:3])
        code, out = 0, ""
        if command[-1] == "list":
            code = lists.pop(0)
            out = "org--tiny:latest" if code == 0 else ""
        elif "show" in command:
            out = "architecture llama"
        elif "--version" in command:
            out = "ollama version is 1.0\n"
        return subprocess.CompletedProcess(command, code, out, "")

    monkeypatch.setattr(apps.subprocess, "run", run)
    monkeypatch.setattr(apps.time, "sleep", lambda _s: None)
    assert apps.ollama(tmp_path, None) == "ollama version is 1.0" and not lists
    assert calls[-1][0] == "rm"


def test_comfyui_folder_names_are_looked_up_in_its_source(tmp_path, monkeypatch):
    (tmp_path / "extra_model_paths.yaml").write_text("av:\n  base_path: /m\n  checkpoints: models/checkpoints\n")
    source = b'folder_names_and_paths["checkpoints"] = 1'
    monkeypatch.setattr(apps.urllib.request, "urlopen", lambda url, timeout: io.BytesIO(source))
    assert "checkpoints" in apps.comfyui(tmp_path, None)
    monkeypatch.setattr(apps.urllib.request, "urlopen", lambda url, timeout: io.BytesIO(b""))
    with pytest.raises(AssertionError, match="no model folder called"):
        apps.comfyui(tmp_path, None)


def test_one_app_that_fails_does_not_hide_the_others(version, monkeypatch, capsys):
    def broken(folder, snapshot):
        raise AssertionError("changed")

    monkeypatch.setattr(apps, "make_version", lambda root: version[1])
    monkeypatch.setattr(apps, "write_out", lambda *a: None)
    monkeypatch.setattr(apps, "huggingface", broken)
    monkeypatch.setattr(apps, "comfyui", lambda folder, snapshot: "ok")
    monkeypatch.setattr(sys, "argv", ["x", "--apps", "huggingface,comfyui"])
    assert apps.main() == 1
    out = capsys.readouterr()
    assert "comfyui: reads the layout (ok)" in out.out and "huggingface: FAILED: changed" in out.err
    monkeypatch.setattr(sys, "argv", ["x", "--apps", "comfyui"])
    assert apps.main() == 0


def test_an_ollama_that_never_listens_is_reported_and_removed(tmp_path, monkeypatch):
    calls = []

    def run(command, **options):
        calls.append(command[1])
        return subprocess.CompletedProcess(command, 0 if command[1] in ("run", "rm") else 1, "", "not listening")

    monkeypatch.setattr(apps.subprocess, "run", run)
    monkeypatch.setattr(apps.time, "sleep", lambda _s: None)
    with pytest.raises(AssertionError, match="not listening"):
        apps.ollama(tmp_path, None)
    assert calls[-1] == "rm"
