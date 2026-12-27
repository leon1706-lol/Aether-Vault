"""The training callbacks that save from the card: commits through the plugins' own path, every N steps."""
from __future__ import annotations

import builtins
from types import SimpleNamespace

import pytest

from av_plugins import _shared
from av_sdk import storage
from tests.driver.accel.test_models import commit

torch = pytest.importorskip("torch")
st = pytest.importorskip("safetensors.torch")


def head(root):
    repository = storage.open_repository(root)
    return repository.resolve("HEAD")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    commit(tmp_path, monkeypatch, [{"seed": torch.ones(1)}])
    return tmp_path


def test_saves_land_on_the_checked_out_branch_and_unchanged_values_add_nothing(repo):
    saver = _shared.GpuSaver(str(repo / "ckpt" / "model.safetensors"), tags=("t",))
    first = saver.save({"w": torch.ones(8)}, "step=1", {"loss": 0.5}).wait(120)
    assert head(repo).commit == first and "ckpt/model.safetensors" in head(repo).files
    assert torch.equal(st.load_file(repo / "ckpt" / "model.safetensors")["w"], torch.ones(8))
    assert saver.save({"w": torch.ones(8)}, "step=2").wait(120) == first
    saver.finish()


def test_without_the_driver_it_says_what_to_install(repo, monkeypatch):
    real = builtins.__import__

    def missing(name, *args, **kwargs):
        if name.startswith("av_driver"):
            raise ImportError(name)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing)
    with pytest.raises(ImportError, match="aether-vault-lite"):
        _shared.GpuSaver(str(repo / "m.safetensors"))


class Recorder:
    def __init__(self, *args):
        self.saved, self.finished = [], 0

    def save(self, state, message, metrics=None):
        self.saved.append((message, metrics))

    def finish(self):
        self.finished += 1


def test_the_lightning_callback_saves_every_n_steps(monkeypatch):
    pytest.importorskip("lightning")
    from av_plugins import lightning
    monkeypatch.setattr(lightning, "GpuSaver", Recorder)
    with pytest.raises(ValueError):
        lightning.AetherVaultGpuCallback("m", every_n_steps=0)
    callback = lightning.AetherVaultGpuCallback("m.safetensors", every_n_steps=2, tag="x")
    module = torch.nn.Linear(1, 1)
    trainer = SimpleNamespace(global_step=1, current_epoch=0, callback_metrics={"loss": torch.tensor(1.5), "n": 2},
                              is_global_zero=True)
    for step in (1, 2, 2, 3, 4):
        trainer.global_step = step
        callback.on_train_batch_end(trainer, module, None, None, 0)
    assert callback.saver.saved == [("epoch=0 step=2", {"loss": 1.5, "n": 2}), ("epoch=0 step=4", {"loss": 1.5, "n": 2})]
    callback.on_train_end(trainer, module)
    trainer.is_global_zero = False
    callback.on_train_end(trainer, module)
    assert callback.saver.finished == 1


def test_the_transformers_callback_saves_every_n_steps(monkeypatch):
    pytest.importorskip("transformers")
    from av_plugins import transformers as plugin
    monkeypatch.setattr(plugin, "GpuSaver", Recorder)
    with pytest.raises(ValueError):
        plugin.AetherVaultGpuTrainerCallback("m", every_n_steps=0)
    callback = plugin.AetherVaultGpuTrainerCallback("m.safetensors", every_n_steps=2)
    state = SimpleNamespace(global_step=1, is_world_process_zero=True, log_history=[{"loss": 2.0}])
    model = torch.nn.Linear(1, 1)
    callback.on_step_end(None, state, None, model=model)
    state.global_step = 2
    callback.on_step_end(None, state, None, model=None)
    callback.on_step_end(None, state, None, model=model)
    assert callback.saver.saved == [("step=2", {"loss": 2.0})]
    callback.on_train_end(None, state, None)
    state.is_world_process_zero = False
    callback.on_train_end(None, state, None)
    assert callback.saver.finished == 1
