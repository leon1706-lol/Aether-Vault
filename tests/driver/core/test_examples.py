"""Every recipe in examples/driver/ runs as written against a scratch repository."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import threading
import urllib.request
from pathlib import Path

import pytest
from click.testing import CliRunner

from av_cli.main import cli
from av_driver import api
from av_sdk import storage

ROOT = Path(__file__).resolve().parents[3] / "examples" / "driver"


def recipe(name):
    spec = importlib.util.spec_from_file_location(f"av_example_{name}", ROOT / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def project(repo, tmp_path_factory, monkeypatch):
    numpy = pytest.importorskip("numpy")
    save_file = pytest.importorskip("safetensors.numpy").save_file

    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path_factory.mktemp("avhome")))
    (repo / "samples").mkdir()
    for index in range(20):
        (repo / "samples" / f"{index:02}.txt").write_bytes(f"sample {index}".encode())
    (repo / "tables").mkdir()
    (repo / "tables" / "a.csv").write_bytes(b"n\n1\n2\n")
    (repo / "tables" / "b.csv").write_bytes(b"n\n39\n")
    save_file({"w": numpy.arange(4, dtype="float32")}, str(repo / "model.safetensors"))
    for args in (["add", "."], ["commit", "-m", "one", "--no-upload"]):
        assert CliRunner().invoke(cli, args).exit_code == 0
    api.enable(["fs", "data"])
    opened = storage.open_repository(repo)
    yield repo, f"av://{opened.project_id or repo.name}@main", opened.resolve("HEAD").commit
    api.stop()  # the recipes leave the runtime running, as they would on a desk


def test_training_loop(project, capsys):
    _repo, base, commit = project
    seen = recipe("training_loop").main(f"{base}/samples", 6)
    expected = hashlib.sha256(b"".join(f"{i:02}.txtsample {i}".encode() for i in range(20))).hexdigest()
    assert seen == expected and commit in capsys.readouterr().out


def test_inference_server(project):
    _repo, base, commit = project
    module = recipe("inference_server")
    state = module.load(f"{base}/model.safetensors")
    assert commit in state["version"] and state["tensors"]["w"]["shape"] == [4]
    server = module.serve(state, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_address[1]}/", timeout=10) as answer:
            assert json.load(answer) == state
    finally:
        server.shutdown()
        server.server_close()


def test_process_data(project):
    pytest.importorskip("pandas")
    pytest.importorskip("fsspec")
    from av_driver.integrations.fsspec import AvFileSystem

    AvFileSystem.clear_instance_cache()
    _repo, base, _commit = project
    assert recipe("process_data").main(f"{base}/tables", "n") == 42.0
    AvFileSystem().invalidate_cache()
    AvFileSystem.clear_instance_cache()


def test_ci_job(project, capfd):
    if not any(api.filesystem_drivers().values()):  # pragma: no cover - a runner without Dokany or FUSE
        pytest.skip("needs a filesystem driver")
    repo, _base, commit = project
    command = [sys.executable, "-c", "print(open('tables/b.csv').read().split()[1]); raise SystemExit(7)"]
    assert recipe("ci_job").main(str(repo), commit, command) == 7
    out = capfd.readouterr().out
    assert "39" in out and f'"commit": "{commit}"' in out and '"tables/b.csv"' in out


def test_sealed_ci_job(project, tmp_path, capfd, monkeypatch):
    if not any(api.filesystem_drivers().values()):  # pragma: no cover - a runner without Dokany or FUSE
        pytest.skip("needs a filesystem driver")
    repo, _base, commit = project
    api.enable(None)
    api.enable(["fs"])
    monkeypatch.chdir(tmp_path)
    command = [sys.executable, "-c", "import sys; print(open(sys.argv[1] + '/tables/b.csv').read().split()[1])", "{mount}"]
    assert recipe("ci/sealed_job").main(str(repo), commit, command) == 0
    assert "39" in capfd.readouterr().out
    assert [f["path"] for f in json.loads((tmp_path / "job.receipt.json").read_text())["files"]] == ["tables/b.csv"]
    assert recipe("ci/sealed_job").main(str(repo), "nothing-like-this", command) != 0
