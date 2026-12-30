"""`av bridge` for MLflow with the real `mlflow`: artifacts logged and read back through AV."""
import json
from pathlib import Path

import pytest
from click.testing import CliRunner

pytest.importorskip("mlflow")

from av_cli import core
from av_cli.main import cli
from av_integrations.bridges.mlflow_store import AvArtifactRepository, split_uri
from av_integrations.bridges.store import BridgeError, Store


@pytest.fixture
def address(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    done = CliRunner().invoke(cli, ["--output", "json", "bridge", "setup", "mlflow", "--repo", str(tmp_path / "vault store")])
    assert done.exit_code == 0, done.output
    return json.loads(done.output)["data"]["changes"]["artifact location"]


def test_setup_says_how_to_use_it(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    done = CliRunner().invoke(cli, ["bridge", "setup", "mlflow"])
    assert done.exit_code == 0 and "artifact_location" in done.output and (tmp_path / ".av").is_dir()
    done = CliRunner().invoke(cli, ["bridge", "remove", "mlflow"])
    assert done.exit_code == 0 and "give new ones another" in done.output


def test_artifacts_are_stored_in_av_and_read_back(address, tmp_path, monkeypatch):
    import mlflow

    monkeypatch.setenv("MLFLOW_DISABLE_AGENT_HINT", "1")
    repository = AvArtifactRepository(f"{address}/run1/artifacts")
    assert repository.prefix == "run1/artifacts"
    source = tmp_path / "src"
    (source / "sub").mkdir(parents=True)
    (source / "a.txt").write_text("alpha", encoding="utf-8")
    (source / "sub" / "b.bin").write_bytes(b"beta")
    repository.log_artifacts(str(source), "model")
    repository.log_artifact(str(source / "a.txt"))
    repository.log_artifacts(str(source / "nothing-here"))

    assert [(f.path, f.is_dir, f.file_size) for f in repository.list_artifacts()] == [("a.txt", False, 5), ("model", True, None)]
    assert [f.path for f in repository.list_artifacts("model")] == ["model/a.txt", "model/sub"]
    assert repository.list_artifacts("nothing") == []
    got = repository.download_artifacts("model", str(tmp_path))
    assert (tmp_path / "model" / "sub" / "b.bin").read_bytes() == b"beta" and got
    with pytest.raises(BridgeError, match="not a path inside"):
        repository.list_artifacts("../..")

    held = Store(split_uri(address)[0], "mlflow")
    assert len(held.entries()) == 3

    # through MLflow itself; an installed package is found by its entry point, which is registered here by hand
    from mlflow.store.artifact.artifact_repository_registry import _artifact_repository_registry

    monkeypatch.setitem(_artifact_repository_registry._registry, "avmlflow", AvArtifactRepository)
    mlflow.set_tracking_uri(f"sqlite:///{(tmp_path / 'tracking.db').as_posix()}")
    experiment = mlflow.create_experiment("bridged", artifact_location=address)
    with mlflow.start_run(experiment_id=experiment) as run:
        mlflow.log_text("hello", "note.txt")
    assert mlflow.artifacts.load_text(f"runs:/{run.info.run_id}/note.txt") == "hello"
    assert any(name.endswith(f"{run.info.run_id}/artifacts/note.txt") for name in held.entries())


def test_the_package_tells_mlflow_about_the_store():
    project = (Path(__file__).resolve().parents[2] / "pyproject.toml").read_text(encoding="utf-8")
    assert f'avmlflow = "{AvArtifactRepository.__module__}:{AvArtifactRepository.__name__}"' in project


def test_addresses_that_are_refused(tmp_path):
    for address in ("s3://bucket/x", "avmlflow://host/x"):
        with pytest.raises(BridgeError, match="not an avmlflow"):
            split_uri(address)
    with pytest.raises(BridgeError, match="no AV repository"):
        split_uri("avmlflow:///" + (tmp_path / "none").as_posix().lstrip("/"))
    core._init_repo_structure(tmp_path)
    assert split_uri("avmlflow:///" + tmp_path.as_posix().lstrip("/")) == (tmp_path, "")
    with pytest.raises(BridgeError):  # a drive letter is read the same way on every system
        split_uri("avmlflow:///C:/no/repository/here")
