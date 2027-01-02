"""The framework and workflow plugins with the real libraries: each trains or runs something tiny and leaves a commit.
Each test is skipped where its library is not installed; CI installs them in separate jobs."""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

from python.av_engine import editions


def commits(repo: Path) -> list[dict]:
    found = [json.loads(p.read_text(encoding="utf-8")) for p in (repo / ".av" / "commits").glob("*.json")]
    return sorted(found, key=lambda c: (c.get("timestamp", ""), c.get("message", "")))


def messages(repo: Path) -> set[str]:
    return {c["message"] for c in commits(repo)}


def data():
    import numpy as np

    rng = np.random.default_rng(0)
    x = rng.random((64, 4)).astype("float32")
    return x, (x.sum(axis=1) > 2).astype("float32")


if importlib.util.find_spec("tensorflow") is None:
    os.environ.setdefault("KERAS_BACKEND", "torch")  # Keras needs a backend; this environment has no TensorFlow


def test_tensorflow(repo):
    tf = pytest.importorskip("tensorflow")
    from av_plugins.keras import AetherVaultCallback, commit_checkpoint

    x, y = data()
    model = tf.keras.Sequential([tf.keras.layers.Input((4,)), tf.keras.layers.Dense(1)])
    model.compile("sgd", "mse")
    model.fit(x, y, epochs=1, verbose=0, callbacks=[AetherVaultCallback("checkpoints/model.keras")])
    tf.train.Checkpoint(value=tf.Variable(1.0)).write("state/ckpt")
    assert commit_checkpoint("state", "tf checkpoint") and messages(repo) == {"epoch=0", "tf checkpoint"}


def test_keras(repo):
    keras = pytest.importorskip("keras")
    from av_plugins.keras import AetherVaultCallback, commit_checkpoint

    x, y = data()
    model = keras.Sequential([keras.layers.Input((4,)), keras.layers.Dense(1)])
    model.compile("sgd", "mse")
    (repo / "data.csv").write_text("a\n")
    model.fit(x, y, epochs=2, verbose=0, callbacks=[
        AetherVaultCallback("checkpoints/model.keras", tag="t", dataset_paths="data.csv")])
    model.fit(x, y, epochs=2, verbose=0, callbacks=[AetherVaultCallback("checkpoints/w.weights.h5", every=2)])
    assert messages(repo) == {"datasets for t", "epoch=0", "epoch=1"}
    assert any("loss" in c["metrics"] for c in commits(repo)) and keras.models.load_model("checkpoints/model.keras")
    with pytest.raises(ValueError):
        AetherVaultCallback("m.keras", every=0)
    (repo / "saved").mkdir()
    (repo / "saved" / "variables").write_bytes(b"v")
    assert commit_checkpoint("saved", "tf checkpoint", {"step": 1}, "tf")
    assert "tf checkpoint" in messages(repo)


def test_jax(repo):
    jax = pytest.importorskip("jax")
    pytest.importorskip("orbax.checkpoint")
    from av_plugins.jax import AetherVaultCheckpointer

    saver = AetherVaultCheckpointer("checkpoints", tag="j")
    with pytest.raises(FileNotFoundError):
        saver.restore()
    state = {"w": jax.numpy.arange(4.0), "step": 1}
    assert saver.save(1, state, {"loss": jax.numpy.float32(0.5)})
    assert saver.save(2, {"w": jax.numpy.arange(4.0) * 2, "step": 2})
    assert saver.restore()["step"] == 2 and saver.restore(1)["w"].tolist() == [0.0, 1.0, 2.0, 3.0]
    saver.finish()
    assert messages(repo) == {"step=1", "step=2"}
    assert [c["metrics"] for c in commits(repo) if c["message"] == "step=1"] == [{"loss": 0.5}]


def test_accelerate(repo, monkeypatch):
    torch = pytest.importorskip("torch")
    accelerate = pytest.importorskip("accelerate")
    from av_plugins.accelerate import finish, save_state

    accelerator = accelerate.Accelerator(cpu=True)
    model = accelerator.prepare(torch.nn.Linear(2, 2))
    assert save_state(accelerator, "checkpoints/step-1", metrics={"loss": torch.tensor(0.25)}, tag="a")
    finish(accelerator, "checkpoints/step-1")
    assert model and messages(repo) == {"state step-1"} and commits(repo)[0]["metrics"] == {"loss": 0.25}
    monkeypatch.setattr(accelerate.Accelerator, "is_main_process", property(lambda self: False))
    assert save_state(accelerator, "checkpoints/step-2") is None


def test_peft(repo):
    torch = pytest.importorskip("torch")
    peft = pytest.importorskip("peft")
    from av_plugins.peft import NOTE, finish, save_adapter

    model = peft.get_peft_model(torch.nn.Sequential(torch.nn.Linear(4, 4)), peft.LoraConfig(target_modules=["0"], r=2))
    assert save_adapter(model, "adapters/first", base="some-org/base", metrics={"loss": 1})
    assert json.loads((repo / "adapters" / "first" / NOTE).read_text()) == {"base_model": "some-org/base"}
    assert save_adapter(model, "adapters/second", base="adapters/first", tag="x")
    note = json.loads((repo / "adapters" / "second" / NOTE).read_text())
    assert note["base_model"] == "adapters/first" and len(note["base_commit"]) == 64
    assert save_adapter(model, "adapters/third", message="no base")
    finish("adapters/third")
    assert all("adapter" in c["tags"] for c in commits(repo))


def test_trl(repo):
    torch = pytest.importorskip("torch")
    pytest.importorskip("trl")
    transformers = pytest.importorskip("transformers")
    from datasets import Dataset
    from tokenizers import Tokenizer, models, pre_tokenizers
    from trl import SFTConfig, SFTTrainer

    from av_plugins.trl import AetherVaultTrlCallback

    words = Tokenizer(models.WordLevel({"<pad>": 0, "<unk>": 1, "a": 2, "b": 3, "c": 4}, unk_token="<unk>"))
    words.pre_tokenizer = pre_tokenizers.Whitespace()
    tokenizer = transformers.PreTrainedTokenizerFast(tokenizer_object=words, pad_token="<pad>", eos_token="<pad>",
                                                     unk_token="<unk>")
    model = transformers.GPT2LMHeadModel(transformers.GPT2Config(vocab_size=5, n_positions=32, n_embd=8, n_layer=1,
                                                                 n_head=1))
    args = SFTConfig(output_dir="out", max_steps=2, save_steps=1, logging_steps=1, per_device_train_batch_size=2,
                     report_to=[], use_cpu=True, max_length=16, save_only_model=True)
    SFTTrainer(model=model, args=args, train_dataset=Dataset.from_dict({"text": ["a b c", "c b a"] * 4}),
               processing_class=tokenizer, callbacks=[AetherVaultTrlCallback(tag="sft")]).train()
    assert torch and {"step=1", "step=2"} <= messages(repo)
    state = type("State", (), {"log_history": [{"reward": 1.5, "rewards/margins": 2.0}, {"loss": 0.1}]})()
    assert AetherVaultTrlCallback._latest_numeric_metrics(state) == {"loss": 0.1, "reward": 1.5, "rewards/margins": 2.0}


def test_sklearn(repo):
    ensemble = pytest.importorskip("sklearn.ensemble")
    from av_plugins.sklearn import save_model

    x, y = data()
    model = ensemble.RandomForestClassifier(n_estimators=2, random_state=0).fit(x, y)
    assert save_model(model, "models/forest.pkl", {"accuracy": 1.0}, tag="s")
    metrics = commits(repo)[0]["metrics"]
    assert metrics["accuracy"] == 1.0 and metrics["param.n_estimators"] == 2
    pytest.importorskip("skops")
    assert save_model(model, "models/forest.skops", message="safe format")


def test_xgboost(repo):
    xgboost = pytest.importorskip("xgboost")
    from av_plugins.xgboost import AetherVaultCallback, save_model

    x, y = data()
    matrix = xgboost.DMatrix(x, label=y)
    booster = xgboost.train({"objective": "binary:logistic"}, matrix, num_boost_round=5, evals=[(matrix, "train")],
                            callbacks=[AetherVaultCallback("models/booster.json", every=2, tag="x")], verbose_eval=False)
    assert {"round=2", "round=4", "round=5"} <= messages(repo)
    assert any("train-logloss" in c["metrics"] for c in commits(repo))
    assert save_model(booster, "models/final.ubj", {"auc": 0.5})
    with pytest.raises(ValueError):
        AetherVaultCallback("m.json", every=0)


def test_lightgbm(repo):
    lightgbm = pytest.importorskip("lightgbm")
    from av_plugins.lightgbm import aether_vault_callback, save_model

    x, y = data()
    train = lightgbm.Dataset(x, label=y)
    booster = lightgbm.train({"objective": "binary", "verbosity": -1, "min_data_in_leaf": 1}, train, num_boost_round=5,
                             valid_sets=[train], callbacks=[aether_vault_callback("models/booster.txt", every=2)])
    assert {"round=2", "round=4", "round=5"} <= messages(repo)
    assert any("training-binary_logloss" in c["metrics"] for c in commits(repo))
    assert save_model(booster, "models/final.txt", {"auc": 0.5}, tag="l")
    with pytest.raises(ValueError):
        aether_vault_callback("m.txt", every=0)


def test_jupyter(repo, capsys):
    interactive = pytest.importorskip("IPython.core.interactiveshell")
    from av_plugins import jupyter

    shell = interactive.InteractiveShell.instance()
    try:
        jupyter.load_ipython_extension(shell)
        shell.run_cell('%%av_commit "from a notebook" out.txt\nopen("out.txt", "w").write("done")')
        assert "from a notebook" in messages(repo)
        shell.run_cell('%%av_commit "nothing new" out.txt\npass')
        shell.run_cell('%%av_commit "fails" out.txt\nraise RuntimeError()')
        shell.run_cell("%av status")
        shell.run_cell("%av log")
        said = capsys.readouterr().out
        assert "nothing to commit" in said and "nothing was committed" in said and "from a notebook" in said
        assert not shell.run_cell("%av push").success
        assert not shell.run_cell("%%av_commit onlyamessage\npass").success
    finally:
        interactive.InteractiveShell.clear_instance()
    (repo / "n.ipynb").write_text('{"cells": []}')
    jupyter.post_save_hook({"type": "file"}, str(repo / "n.ipynb"))
    jupyter.post_save_hook({"type": "notebook"}, str(repo / "n.ipynb"))
    assert "notebook n.ipynb saved" in messages(repo)
    warned = []
    manager = type("M", (), {"log": type("L", (), {"warning": staticmethod(lambda *a: warned.append(a))})})()
    jupyter.post_save_hook({"type": "notebook"}, str(repo.parent / "outside.ipynb"), manager)
    jupyter.post_save_hook({"type": "notebook"}, str(repo.parent / "outside.ipynb"))
    assert len(warned) == 1


def test_airflow(repo):
    pytest.importorskip("airflow")
    from av_plugins.airflow import AetherVaultCommitOperator

    (repo / "out.bin").write_bytes(b"made by a task")
    operator = AetherVaultCommitOperator(task_id="version", paths=["out.bin"], repo=str(repo), message="nightly")
    assert operator.execute({"run_id": "manual__1"})
    assert "airflow" in commits(repo)[0]["tags"] and commits(repo)[0].get("run_id") == "manual__1"


def test_prefect(repo):
    prefect = pytest.importorskip("prefect")
    from av_plugins.prefect import commit_task
    from prefect.testing.utilities import prefect_test_harness

    (repo / "out.bin").write_bytes(b"made by a flow")

    @prefect.flow
    def build():
        return commit_task(["out.bin"], "from a flow", repo=str(repo))

    with prefect_test_harness():
        assert build()
    assert "prefect" in commits(repo)[0]["tags"] and commits(repo)[0].get("run_id")


def test_dagster(repo):
    dagster = pytest.importorskip("dagster")
    from av_plugins.dagster import AetherVaultIOManager

    @dagster.asset
    def features():
        (repo / "features.bin").write_bytes(b"features")
        return str(repo / "features.bin")

    @dagster.asset
    def model(features):
        (repo / "model.bin").write_bytes(Path(features).read_bytes() + b" model")
        return [str(repo / "model.bin")]

    @dagster.asset
    def nothing():
        return None

    result = dagster.materialize([features, model, nothing],
                                 resources={"io_manager": AetherVaultIOManager(repo=str(repo))})
    assert result.success and messages(repo) == {"asset features", "asset model"}
    assert all(c.get("run_id") == result.run_id for c in commits(repo))


def test_ray(repo):
    ray_train = pytest.importorskip("ray.train")
    from av_plugins.ray import AetherVaultCallback

    class Checkpoint:
        def to_directory(self, path):
            Path(path).mkdir(parents=True)
            (Path(path) / "model.bin").write_bytes(b"w")

    callback = AetherVaultCallback(str(repo / "checkpoints"), tag="r")
    assert isinstance(callback, ray_train.UserCallback)
    callback.after_report(None, [{"loss": 0.5}], Checkpoint())
    callback.after_report(None, {"loss": 0.4}, None)
    assert messages(repo) == {"report=1"} and commits(repo)[0]["metrics"] == {"loss": 0.5}


def test_trackers(repo, tmp_path):
    mlflow = pytest.importorskip("mlflow")
    from av_plugins._shared import commit_outputs
    from av_plugins.trackers import link_run

    (repo / "out.bin").write_bytes(b"x")
    made = commit_outputs("out.bin", "first", repo=repo)
    mlflow.set_tracking_uri(f"sqlite:///{tmp_path / 'mlflow.db'}")
    assert link_run(repo=str(repo)) == []
    with mlflow.start_run() as run:
        assert link_run(repo=str(repo)) == [f"mlflow-run:{run.info.run_id}"]
    assert mlflow.get_run(run.info.run_id).data.tags["aether_vault.commit"] == made


@pytest.mark.parametrize("name, module", [("wandb", "run"), ("comet_ml", "get_global_experiment"), ("clearml", "Task")])
def test_trackers_that_need_an_account(repo, monkeypatch, name, module):
    """Stand-ins with the calls of each library's documented interface."""
    import sys
    import types

    from av_plugins.trackers import link_run

    written = {}
    active = types.SimpleNamespace(summary=written, path="e/p/r1", id="r1", get_key=lambda: "r1",
                                   log_other=written.__setitem__, set_user_properties=written.update)
    fake = types.SimpleNamespace(run=active, get_global_experiment=lambda: active,
                                 Task=types.SimpleNamespace(current_task=lambda: active))
    monkeypatch.setitem(sys.modules, name, fake)
    tags = link_run(commit="c" * 64)
    assert tags and written["aether_vault.commit"] == "c" * 64
    idle = types.SimpleNamespace(run=None, get_global_experiment=lambda: None,
                                 Task=types.SimpleNamespace(current_task=lambda: None))
    monkeypatch.setitem(sys.modules, name, idle)
    assert link_run(commit="c" * 64) == []


def test_lite_has_no_plugins_that_commit_by_themselves(repo, monkeypatch):
    from av_engine import editions as installed

    for module in (editions, installed):
        monkeypatch.setattr(module, "is_lite", lambda: True)
    from av_engine.exceptions import AetherVaultException

    from av_plugins._shared import require_main
    from av_plugins.peft import save_adapter

    with pytest.raises(AetherVaultException, match="AV Main"):
        require_main("x")
    with pytest.raises(AetherVaultException):
        save_adapter(None, "a")


def test_numbers_and_workflow_commits(repo):
    from av_plugins._shared import commit_outputs, numbers

    array = type("A", (), {"item": lambda self: (_ for _ in ()).throw(ValueError())})()
    assert numbers({"a": 1, "b": True, "c": "x", "d": float("nan"), "e": array, "f": 0.5}) == {"a": 1, "f": 0.5}
    assert commit_outputs([], "nothing") is None


def test_ray_train_for_real(repo, tmp_path_factory):
    pytest.importorskip("ray.train")
    import ray

    from ray.train import RunConfig, ScalingConfig
    try:
        from ray.train.v2.api.data_parallel_trainer import DataParallelTrainer
    except ImportError:
        pytest.skip("this Ray has no Train V2")

    from av_plugins.ray import AetherVaultCallback

    def loop():
        import tempfile
        from pathlib import Path

        from ray import train

        for step in range(2):
            folder = Path(tempfile.mkdtemp())
            (folder / "model.bin").write_bytes(f"weights {step}".encode())
            train.report({"loss": 1.0 - step / 2}, checkpoint=train.Checkpoint.from_directory(str(folder)))

    ray.init(num_cpus=2, include_dashboard=False, runtime_env={"env_vars": {"PYTHONPATH": os.pathsep.join(sys.path)}})
    try:
        DataParallelTrainer(
            loop, scaling_config=ScalingConfig(num_workers=1),
            run_config=RunConfig(storage_path=str(tmp_path_factory.mktemp("ray")),
                                 callbacks=[AetherVaultCallback(str(repo / "checkpoints"), tag="real")]),
        ).fit()
    finally:
        ray.shutdown()
    assert messages(repo) == {"report=1", "report=2"}
    assert {c["metrics"]["loss"] for c in commits(repo)} == {1.0, 0.5}


@pytest.mark.parametrize("plugin, libraries, extra", [
    ("keras", ["keras", "tensorflow"], "keras"), ("airflow", ["airflow"], "airflow"), ("prefect", ["prefect"], "prefect"),
    ("dagster", ["dagster"], "dagster"), ("ray", ["ray"], "ray"), ("trl", ["transformers"], "trl"),
    ("xgboost", ["xgboost"], "xgboost")])
def test_a_missing_library_names_its_extra(monkeypatch, plugin, libraries, extra):
    for name in [*libraries, "keras.callbacks", "tensorflow.keras.callbacks", "airflow.sdk", "airflow.models",
                 "prefect.runtime", "ray.train", "xgboost.callback", "av_plugins.transformers"]:
        if name.split(".")[0] in libraries or name == "av_plugins.transformers" and plugin == "trl":
            monkeypatch.setitem(sys.modules, name, None)
    monkeypatch.delitem(sys.modules, f"av_plugins.{plugin}", raising=False)
    with pytest.raises(ImportError, match=rf"aether-vault\[{extra}\]"):
        importlib.import_module(f"av_plugins.{plugin}")


@pytest.mark.parametrize("call, library, extra", [
    (lambda: importlib.import_module("av_plugins.jax")._orbax(), "orbax", "jax"),
    (lambda: importlib.import_module("av_plugins.lightgbm")._lightgbm(), "lightgbm", "lightgbm")])
def test_a_missing_library_used_later_names_its_extra(monkeypatch, call, library, extra):
    for name in (library, f"{library}.checkpoint"):
        monkeypatch.setitem(sys.modules, name, None)
    with pytest.raises(ImportError, match=rf"aether-vault\[{extra}\]"):
        call()


def test_a_skops_file_needs_skops(repo, monkeypatch):
    from av_plugins.sklearn import save_model

    monkeypatch.setitem(sys.modules, "skops.io", None)
    monkeypatch.setitem(sys.modules, "skops", None)
    with pytest.raises(ImportError, match="skops"):
        save_model(object(), "m.skops")


def test_an_adapter_names_the_base_its_config_names(repo):
    from av_plugins.peft import NOTE, save_adapter

    class Model:
        peft_config = {"default": type("C", (), {"base_model_name_or_path": "org/base"})()}

        def save_pretrained(self, path):
            Path(path).mkdir(parents=True, exist_ok=True)
            (Path(path) / "adapter.bin").write_bytes(b"a")

    assert save_adapter(Model(), "adapters/configured")
    assert json.loads((repo / "adapters" / "configured" / NOTE).read_text()) == {"base_model": "org/base"}
