"""Lightning and Transformers plugin logic with stand-in framework base classes (the real libraries run in the plugin CI job)."""
import importlib
import json
import sys
import types
from pathlib import Path

import pytest


class Recorder:
    def __init__(self):
        self.commits, self.pushes = [], []

    def commit(self, root, paths, message, **kw):
        self.commits.append((root, list(paths), message, kw))

    def push(self, root):
        self.pushes.append(root)


def load_plugin(monkeypatch, name, fake_modules, base_attr):
    for mod_name, attrs in fake_modules.items():
        mod = types.ModuleType(mod_name)
        for k, v in attrs.items():
            setattr(mod, k, v)
        monkeypatch.setitem(sys.modules, mod_name, mod)
    sys.modules.pop(f"av_plugins.{name}", None)
    module = importlib.import_module(f"av_plugins.{name}")
    rec = Recorder()
    monkeypatch.setattr(module, "commit_scoped", rec.commit)
    monkeypatch.setattr(module, "push_pending", rec.push)
    monkeypatch.setattr(module, "resolve_repo_root", lambda p: Path(p))
    shared = importlib.import_module("av_plugins._shared")  # the training mixin commits from there
    monkeypatch.setattr(shared, "commit_scoped", rec.commit)
    monkeypatch.setattr(shared, "resolve_repo_root", lambda p: Path(p))
    return module, rec


@pytest.fixture
def lightning(monkeypatch):
    class Callback:
        pass

    for gone in ("lightning", "lightning.pytorch", "lightning.pytorch.callbacks", "pytorch_lightning", "pytorch_lightning.callbacks"):
        monkeypatch.delitem(sys.modules, gone, raising=False)
    yield load_plugin(monkeypatch, "lightning", {"lightning": {}, "lightning.pytorch": {}, "lightning.pytorch.callbacks": {"Callback": Callback}}, "Callback")
    sys.modules.pop("av_plugins.lightning", None)


class Num:
    def __init__(self, v):
        self.v = v

    def item(self):
        return self.v


def test_lightning_callback_flow(lightning, tmp_path):
    module, rec = lightning
    ckpt = tmp_path / "best.ckpt"
    ckpt.write_bytes(b"x")
    data = tmp_path / "data.csv"
    data.write_text("a")
    cb = module.AetherVaultCallback(checkpoint_paths=str(ckpt), dataset_paths=str(data), tag="exp")
    assert cb.checkpoint_paths == [str(ckpt)] and cb.dataset_paths == [str(data)]
    cb.on_train_start(None, None)
    assert rec.commits[0][3]["tags"] == ("dataset",) and rec.commits[0][2] == "datasets for exp"
    trainer = types.SimpleNamespace(callback_metrics={"loss": Num(0.5), "acc": 0.9}, current_epoch=2, global_step=40)
    cb.on_save_checkpoint(trainer, None, {})
    _, paths, message, kw = rec.commits[1]
    assert paths == [str(ckpt)] and message == "epoch=2 step=40" and kw["tags"] == ("exp",) and kw["metrics"] == {"loss": 0.5, "acc": 0.9}
    cb.on_train_end(trainer, None)
    assert rec.pushes == [tmp_path]


def test_lightning_resolves_paths_from_trainer(lightning, tmp_path):
    module, rec = lightning
    best, last = tmp_path / "best.ckpt", tmp_path / "last.ckpt"
    best.write_bytes(b"1")
    cb = module.AetherVaultCallback()
    trainer = types.SimpleNamespace(checkpoint_callback=types.SimpleNamespace(best_model_path=str(best), last_model_path=str(last)),
                                    callback_metrics={}, current_epoch=0, global_step=0)
    assert cb._resolve_checkpoint_paths(trainer) == [str(best)]
    cb.on_save_checkpoint(trainer, None, {})
    assert rec.commits[0][3]["tags"] == ()
    cb.on_train_start(None, None)
    assert len(rec.commits) == 1
    empty = types.SimpleNamespace(checkpoint_callback=None)
    assert cb._resolve_checkpoint_paths(empty) == []
    cb.on_save_checkpoint(empty, None, {})
    cb.on_train_end(empty, None)
    assert rec.pushes == [] and len(rec.commits) == 1


def test_lightning_import_checkpoint(lightning, tmp_path, monkeypatch):
    module, rec = lightning
    ckpt = tmp_path / "a.ckpt"
    ckpt.write_bytes(b"x")
    module.import_checkpoint(ckpt, repo_root=tmp_path, tag="t", metrics={"loss": 1})
    assert rec.commits[0][3] == {"tags": ("lightning-import", "t"), "metrics": {"loss": 1}}
    torch = types.ModuleType("torch")
    torch.load = lambda path, map_location, weights_only: {"callback_metrics": {"loss": Num(0.25), "n": 3}}
    monkeypatch.setitem(sys.modules, "torch", torch)
    module.import_checkpoint(ckpt)
    assert rec.commits[1][3]["metrics"] == {"loss": 0.25, "n": 3} and rec.commits[1][3]["tags"] == ("lightning-import",)
    torch.load = lambda *a, **k: [1]
    module.import_checkpoint(ckpt)
    assert rec.commits[2][3]["metrics"] == {}
    torch.load = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("bad"))
    module.import_checkpoint(ckpt)
    assert rec.commits[3][3]["metrics"] == {}


def test_lightning_falls_back_to_legacy_package_and_errors(monkeypatch):
    class Callback:
        pass

    for gone in ("lightning", "lightning.pytorch", "lightning.pytorch.callbacks"):
        monkeypatch.setitem(sys.modules, gone, None)
    legacy, _ = load_plugin(monkeypatch, "lightning", {"pytorch_lightning": {}, "pytorch_lightning.callbacks": {"Callback": Callback}}, "Callback")
    assert legacy.AetherVaultCallback.__mro__[1] is Callback
    monkeypatch.setitem(sys.modules, "pytorch_lightning", None)
    monkeypatch.setitem(sys.modules, "pytorch_lightning.callbacks", None)
    sys.modules.pop("av_plugins.lightning", None)
    with pytest.raises(ImportError, match=r"aether-vault\[lightning\]"):
        importlib.import_module("av_plugins.lightning")
    sys.modules.pop("av_plugins.lightning", None)


@pytest.fixture
def hf(monkeypatch):
    class TrainerCallback:
        pass

    yield load_plugin(monkeypatch, "transformers", {"transformers": {"TrainerCallback": TrainerCallback}}, "TrainerCallback")
    sys.modules.pop("av_plugins.transformers", None)


def test_transformers_callback_flow(hf, tmp_path):
    module, rec = hf
    out = tmp_path / "out"
    (out / "checkpoint-10").mkdir(parents=True)
    data = tmp_path / "d.csv"
    data.write_text("1")
    cb = module.AetherVaultTrainerCallback(dataset_paths=str(data), tag="r1")
    cb.on_train_begin(None, None, None)
    assert rec.commits[0][3]["tags"] == ("dataset",)
    args = types.SimpleNamespace(output_dir=str(out) + "/")
    state = types.SimpleNamespace(global_step=10, log_history=[{"loss": 1.0, "note": "x"}, {"text": "only", "flag": True}])
    assert cb._latest_numeric_metrics(state) == {"loss": 1.0}
    assert cb._latest_numeric_metrics(types.SimpleNamespace(log_history=[])) == {}
    cb.on_save(args, state, None)
    _, paths, message, kw = rec.commits[1]
    assert paths == [f"{out}/checkpoint-10"] and message == "step=10" and kw["tags"] == ("r1",) and kw["metrics"] == {"loss": 1.0}
    state.global_step = 99
    cb.on_save(args, state, None)
    assert len(rec.commits) == 2
    cb.on_train_end(args, state, None)
    assert rec.pushes == [out]
    bare = module.AetherVaultTrainerCallback()
    bare.on_train_begin(None, None, None)
    assert len(rec.commits) == 2


def test_transformers_import_checkpoint(hf, tmp_path):
    module, rec = hf
    ckpt = tmp_path / "checkpoint-5"
    ckpt.mkdir()
    (ckpt / "trainer_state.json").write_text(json.dumps({"log_history": [{"loss": 2.0}, {"epoch": 1.0, "ok": True, "name": "n"}]}))
    module.import_checkpoint(str(ckpt), repo_root=tmp_path, tag="t")
    assert rec.commits[0][3] == {"tags": ("transformers-import", "t"), "metrics": {"epoch": 1.0}}
    (ckpt / "trainer_state.json").write_text("{not json")
    module.import_checkpoint(str(ckpt))
    assert rec.commits[1][3]["metrics"] == {}
    (ckpt / "trainer_state.json").unlink()
    module.import_checkpoint(str(ckpt))
    assert rec.commits[2][3]["metrics"] == {}


def test_transformers_missing_dependency(monkeypatch):
    monkeypatch.setitem(sys.modules, "transformers", None)
    sys.modules.pop("av_plugins.transformers", None)
    with pytest.raises(ImportError, match=r"aether-vault\[transformers\]"):
        importlib.import_module("av_plugins.transformers")
