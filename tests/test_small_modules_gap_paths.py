# ruff: noqa: F811
"""Plugins (pytorch, mlflow) with stand-in frameworks, plus the small helpers: pointers, index, attributes, notebooks, units."""
import importlib
import json
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_plugins_fake_frameworks import load_plugin  # noqa: E402


def torch_module(saved, load):
    return {"torch": {"save": lambda payload, path: saved.append((payload, path)), "load": load}}


def test_pytorch_plugin_requires_torch(monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", None)
    sys.modules.pop("av_plugins.pytorch", None)
    with pytest.raises(ImportError, match=r"aether-vault\[pytorch\]"):
        importlib.import_module("av_plugins.pytorch")
    sys.modules.pop("av_plugins.pytorch", None)


def test_pytorch_extra_payload_and_unsafe_checkpoint_fallback(monkeypatch, tmp_path):
    saved = []
    attempts = []

    def load(path, map_location=None, weights_only=True):
        attempts.append(weights_only)
        if weights_only:
            raise RuntimeError("unsafe pickle")
        return {"metrics": {"loss": 1.5}}

    module, rec = load_plugin(monkeypatch, "pytorch", torch_module(saved, load), "x")
    checkpointer = module.AetherVaultCheckpointer(tmp_path / "ckpts", repo_root=tmp_path)
    checkpointer.save(epoch=1, extra={"note": "n"})
    assert saved[0][0]["note"] == "n"
    assert module.load_checkpoint("c.pt") == {"metrics": {"loss": 1.5}} and attempts == [True, False]
    ckpt = tmp_path / "a.pt"
    ckpt.write_bytes(b"x")
    module.import_checkpoint(str(ckpt), repo_root=tmp_path)
    assert rec.commits[-1][3]["metrics"] == {"loss": 1.5}
    monkeypatch.setattr(module, "load_checkpoint", lambda path: (_ for _ in ()).throw(RuntimeError("corrupt")))
    module.import_checkpoint(str(ckpt), repo_root=tmp_path)
    assert rec.commits[-1][3]["metrics"] == {}
    sys.modules.pop("av_plugins.pytorch", None)


class FakeMlflow:
    def __init__(self, artifacts, files):
        self.artifacts, self.files = artifacts, files

    def __call__(self, tracking_uri=None):
        return self

    def get_run(self, run_id):
        return types.SimpleNamespace(data=types.SimpleNamespace(metrics={"loss": 0.5}, params={"lr": "0.1"}))

    def list_artifacts(self, run_id):
        return self.artifacts

    def download_artifacts(self, run_id, path, dst_path):
        for name in self.files:
            (Path(dst_path) / name).write_text("x")
        return dst_path


def load_mlflow(monkeypatch, client):
    for name, attrs in (("mlflow", {}), ("mlflow.tracking", {"MlflowClient": client})):
        module = types.ModuleType(name)
        module.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules, name, module)
    sys.modules.pop("av_plugins.mlflow", None)
    plugin = importlib.import_module("av_plugins.mlflow")
    commits = []
    monkeypatch.setattr(plugin, "commit_scoped", lambda root, paths, message, **kw: commits.append((root, paths, message, kw)))
    monkeypatch.setattr(plugin, "resolve_repo_root", lambda p: Path(p))
    return plugin, types.SimpleNamespace(commits=commits)


def test_mlflow_import_run_paths(monkeypatch, tmp_path):
    module, rec = load_mlflow(monkeypatch, FakeMlflow(["a"], ["m.bin"]))
    (tmp_path / "mlflow_imports" / "r1").mkdir(parents=True)
    (tmp_path / "mlflow_imports" / "r1" / "stale.txt").write_text("old")
    module.import_run("r1", tmp_path, tag="t")
    assert not (tmp_path / "mlflow_imports" / "r1" / "stale.txt").exists()
    assert rec.commits[0][3]["tags"] == ("mlflow-import", "lr=0.1", "t") and rec.commits[0][3]["metrics"] == {"loss": 0.5}
    module, _ = load_mlflow(monkeypatch, FakeMlflow(["a"], []))
    with pytest.raises(Exception, match="has no artifacts"):
        module.import_run("r2", tmp_path)
    sys.modules.pop("av_plugins.mlflow", None)


def test_mlflow_plugin_requires_mlflow(monkeypatch):
    monkeypatch.setitem(sys.modules, "mlflow", None)
    monkeypatch.setitem(sys.modules, "mlflow.tracking", None)
    sys.modules.pop("av_plugins.mlflow", None)
    with pytest.raises(ImportError, match=r"aether-vault\[mlflow\]"):
        importlib.import_module("av_plugins.mlflow")
    sys.modules.pop("av_plugins.mlflow", None)


def test_pointer_inputs_are_validated():
    from python.av_engine import pointer

    path = Path("f.bin")
    with pytest.raises(ValueError, match="Invalid SHA256"):
        pointer.create_pointer(path, "zz", 1)
    with pytest.raises(ValueError, match="Invalid file size"):
        pointer.create_pointer(path, "a" * 64, -1)
    with pytest.raises(ValueError, match="newline"):
        pointer.create_pointer(Path("a\nb"), "a" * 64, 1)


def test_corrupt_index_is_refused_not_overwritten(tmp_path):
    from python.av_engine.exceptions import CorruptStateError
    from python.av_engine.index import Index

    (tmp_path / ".av").mkdir()
    (tmp_path / ".av" / "index").write_text(json.dumps({"entries": [], "removed": []}))
    with pytest.raises(CorruptStateError):
        Index(tmp_path)
    idx = Index.__new__(Index)
    idx.entries, idx.removed = {"a": {"hash": "h"}}, ["z"]
    assert '"removed":["z"]' in idx.serialize()


def test_unreadable_attribute_files_are_ignored(tmp_path):
    from python.av_engine import attributes

    (tmp_path / ".avattributes").mkdir()
    assert attributes.load_attributes(tmp_path) == []


def test_notebook_formats_and_removals(tmp_path):
    from python.av_engine.sci import notebook

    old = tmp_path / "o.ipynb"
    old.write_text(json.dumps({"worksheets": [{"cells": [{"cell_type": "code", "input": ["a = 1\n"]}, {"cell_type": "code", "input": "b = 2"}]}]}))
    cells = notebook.read_cells(str(old))
    assert [c["source"] for c in cells] == ["a = 1\n", "b = 2"]
    result = notebook.diff_cells(cells, cells[:1])
    assert result["removed"] == 1 and result["details"][0]["kind"] == "removed"


def test_units_without_pint_and_non_numeric_values(monkeypatch):
    from python.av_engine.sci import formats, units

    monkeypatch.setitem(sys.modules, "pint", None)
    monkeypatch.setattr(units, "_registry", {})
    with pytest.raises(formats.MissingExtra):
        units.registry()
    monkeypatch.undo()
    monkeypatch.setattr(units, "_registry", {})
    pytest.importorskip("pint")
    assert units.parse("1") == units.parse("dimensionless")
    rows = units.check_metrics({"x": "text", "x__unit": "m"}, {"x": "m"})
    assert rows[0]["status"] == "no_metric"


def test_launcher_spawn_failures_never_fail_the_command(tmp_path, monkeypatch):
    from python.av_engine import daemon_common
    from python.av_engine import daemon_client
    from python.av_cli import launcher

    (tmp_path / ".av").mkdir()
    monkeypatch.setattr(launcher, "_repo_root_or_none", lambda: tmp_path)
    monkeypatch.setattr(daemon_common, "enabled_mode", lambda root=None: "use_only" if root is None else "auto_spawn")
    monkeypatch.setattr(daemon_client, "call_daemon", lambda *a: None)
    monkeypatch.setattr(daemon_client, "maybe_auto_spawn", lambda *a: (_ for _ in ()).throw(OSError("no spawn")))
    assert launcher._try_daemon(["status"]) is None
