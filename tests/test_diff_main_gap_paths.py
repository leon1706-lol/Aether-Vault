"""cmd_diff rendering and error branches, plus the bare-`av` REPL entry and deprecated-alias notice in main."""
import json
import sys
import types

import pytest
from click.testing import CliRunner

from av_areas.vault.service import compare
from python.av_cli.deprecated import deprecated_alias
from python.av_cli.main import cli
from python.av_engine import threads
from python.av_engine.sci import formats


def av(*args):
    return CliRunner().invoke(cli, list(args))


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setattr("python.av_engine.client.VaultClient.server_available", lambda self: False)
    assert av("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    for text in ("one", "two"):
        (tmp_path / "f.txt").write_text(text)
        av("add", "f.txt")
        assert av("commit", "-m", text, "--no-upload").exit_code == 0
    return tmp_path


def _stub_commits(monkeypatch):
    import python.av_engine.handoff as handoff

    real = handoff.load_commit
    monkeypatch.setattr(handoff, "load_commit", lambda root, h: {**(real(root, h) or {}), "tree": {"n.ipynb": {}, "w.npz": {}}})


def test_diff_prints_models_chunks_datasets_and_notebooks(repo, monkeypatch):
    import python.av_engine.semdiff as semdiff

    _stub_commits(monkeypatch)

    fake = {"files": {"changed": [{"path": "n.ipynb"}, {"path": "w.npz"}]}, "chunks": {"reused": 2, "new": 1},
            "datasets": ["d.csv"], "totals": {"bytes_before": 0, "bytes_after": 0},
            "models": [{"path": "m.safetensors", "layers_changed": 1, "layers_total": 4, "pct": 0.25,
                        "largest_moved": [{"name": "l0", "size": 8}]}]}
    monkeypatch.setattr(semdiff, "diff_trees", lambda old, new: dict(fake))
    monkeypatch.setattr(semdiff, "human_summary", lambda sd: "summary")
    monkeypatch.setattr(compare, "_notebook_diff", lambda *a: {"path": "n.ipynb", "error": "bad notebook"})
    monkeypatch.setattr(compare, "_content_diff", lambda *a, **k: {"path": "w.npz", "error": "unreadable"})
    out = av("diff", "--content").output
    assert "1/4 layers moved" in out and "- l0 (8 bytes)" in out and "chunks reused: 2, new: 1" in out
    assert "datasets touched: d.csv" in out and "notebook n.ipynb: bad notebook" in out and "content w.npz: unreadable" in out


def test_diff_prints_notebook_and_array_rows(repo, monkeypatch):
    import python.av_engine.semdiff as semdiff

    _stub_commits(monkeypatch)

    monkeypatch.setattr(semdiff, "diff_trees", lambda old, new: {
        "files": {"changed": [{"path": "n.ipynb"}, {"path": "w.npz"}]}, "chunks": {"reused": 0, "new": 0},
        "datasets": [], "models": [], "totals": {"bytes_before": 0, "bytes_after": 0}})
    monkeypatch.setattr(semdiff, "human_summary", lambda sd: "summary")
    monkeypatch.setattr(compare, "_notebook_diff", lambda *a: {
        "path": "n.ipynb", "changed": 1, "added": 0, "removed": 0,
        "details": [{"kind": "edited", "index": 0, "type": "code", "preview": "x=1"}]})
    rows = [{"name": "a", "same_shape": False, "shape_a": (2,), "shape_b": (3,)},
            {"name": "b", "same_shape": True, "max_abs": 1, "rel_l2": 0.5, "frac_changed": 0.25}]
    monkeypatch.setattr(compare, "_content_diff", lambda *a, **k: {
        "path": "w.npz", "format": "npz", "arrays_changed": 2, "arrays_unchanged": 0, "arrays_added": [],
        "arrays_removed": [], "arrays": rows})
    out = av("diff", "--content").output
    assert "1 changed, 0 added, 0 removed" in out and "edited" in out
    assert "shape (3,) -> (2,)" in out and "changed 25.00%" in out


def test_diff_with_an_unknown_target_and_bad_device(repo, monkeypatch):
    assert av("diff", "HEAD", "nonexistent-ref").exit_code != 0
    from python.av_engine.sci import device as sci_device

    monkeypatch.setattr(sci_device, "resolve", lambda d: (_ for _ in ()).throw(formats.SciError("no gpu")))
    (repo / "w.npz").write_bytes(b"x")
    av("add", "w.npz")
    av("commit", "-m", "w", "--no-upload")
    (repo / "w.npz").write_bytes(b"y")
    av("add", "w.npz")
    av("commit", "-m", "w2", "--no-upload")
    result = av("diff", "--content", "--device", "cuda")
    assert result.exit_code == 15 and "no gpu" in result.output


class Arr:
    def __init__(self, readable=True):
        self.readable = readable


class Container:
    def __init__(self, arrays):
        self.arrays = arrays

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_content_diff_skips_unreadable_arrays_and_reports_reader_errors(tmp_path, monkeypatch):
    from python.av_engine.sci import arrays

    monkeypatch.setattr(formats, "detect", lambda path: "npz")
    monkeypatch.setattr(compare, "read_committed_to_temp", lambda *a: tmp_path / "x")
    containers = iter([Container({"a": Arr(False), "b": Arr()}), Container({"a": Arr(), "b": Arr()})])
    monkeypatch.setattr(formats, "open_container", lambda path, kind: next(containers))
    monkeypatch.setattr(arrays, "compare", lambda a, b, **k: {"same_shape": True, "frac_changed": 0, "nan_mismatch": False,
                                                              "rel_l2": 0})
    out = compare._content_diff(tmp_path, "w.npz", {}, {}, tmp_path, rtol=1e-5, atol=1e-8, device="cpu", max_arrays=5)
    assert out["arrays_unreadable"] == 1 and out["arrays_unchanged"] == 1
    monkeypatch.setattr(formats, "open_container", lambda path, kind: (_ for _ in ()).throw(formats.SciError("broken")))
    assert compare._content_diff(tmp_path, "w.npz", {}, {}, tmp_path, rtol=1, atol=1, device="cpu", max_arrays=5)["error"] == "broken"
    monkeypatch.setattr(formats, "detect", lambda path: None)
    assert compare._content_diff(tmp_path, "x.txt", {}, {}, tmp_path, rtol=1, atol=1, device="cpu", max_arrays=5) is None
    from python.av_engine.sci import notebook

    monkeypatch.setattr(notebook, "read_cells", lambda p: (_ for _ in ()).throw(formats.SciError("nb broken")))
    monkeypatch.setattr(compare, "read_committed_to_temp", lambda *a: tmp_path / "n.ipynb")
    assert compare._notebook_diff(tmp_path, "n.ipynb", {}, {}, tmp_path)["error"] == "nb broken"


def test_aether_core_loader_caches_a_missing_extension(monkeypatch):
    monkeypatch.setattr(threads, "_aether_core", threads._aether_core)  # restored on teardown; the loader assigns it directly
    monkeypatch.setattr(threads, "_aether_core_load_attempted", False)
    monkeypatch.setitem(sys.modules, "aether_core", None)
    assert threads._get_aether_core() is None
    fake = types.ModuleType("aether_core")
    monkeypatch.setattr(threads, "_aether_core_load_attempted", False)
    monkeypatch.setitem(sys.modules, "aether_core", fake)
    assert threads._get_aether_core() is fake


def test_bare_av_without_a_repo_prints_help_and_with_one_opens_the_repl(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    out = CliRunner().invoke(cli, [])
    assert "Run `av init` to get started." in out.output
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    assert av("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    from python.av_cli import cmd_repo, repl

    seen = []
    monkeypatch.setattr(cmd_repo, "_reconnect_existing_repo", lambda root, cfg: seen.append("reconnect"))
    monkeypatch.setattr(repl, "run_repl", lambda root, login_mode: seen.append(login_mode))
    assert CliRunner().invoke(cli, []).exit_code == 0
    assert seen[0] == "reconnect" and len(seen) == 2


def test_deprecated_alias_prints_a_notice_outside_json_mode(monkeypatch):
    import click

    @click.command("old")
    def old():
        click.echo("ran")

    alias = deprecated_alias(old, "av new")
    result = CliRunner().invoke(alias, [])
    assert "ran" in result.output and "Deprecated: `av old` moves to `av new`" in result.output
    assert json is not None
