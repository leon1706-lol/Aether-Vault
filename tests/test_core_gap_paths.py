"""core.py: extension failure fallbacks, queue and snapshot corruption handling, and the unusual commit paths."""
import hashlib
from pathlib import Path

import pytest

from python.av_cli import core
from python.av_cli.core import _compute_stage_result
from _engine_patch import patch_engine  # noqa: E402


def _repo(tmp_path):
    (tmp_path / ".av").mkdir()
    (tmp_path / ".av" / "config").write_text('{"lfs_threshold_mb": 1}')
    return tmp_path


class RaisingCore:
    def hash_file(self, path):
        raise RuntimeError("native hash failed")

    def hash_and_copy(self, src, dst):
        raise RuntimeError("native copy failed")

    def stage_safetensors(self, *a):
        raise RuntimeError("fused safetensors failed")

    def split_and_hash_safetensors(self, path):
        raise RuntimeError("legacy split failed")

    def stage_cdc(self, *a):
        raise RuntimeError("fused cdc failed")

    def chunk_and_hash_file(self, path):
        raise RuntimeError("legacy cdc failed")


def test_hash_file_falls_back_when_the_extension_raises(tmp_path, monkeypatch, capsys):
    f = tmp_path / "f.bin"
    f.write_bytes(b"abc")
    patch_engine(monkeypatch, "_get_aether_core", lambda: RaisingCore())
    patch_engine(monkeypatch, "_native_threads_configured", False)
    patch_engine(monkeypatch, "configure_native_threads", lambda root: None)
    assert core.hash_file_safe(str(f)) == hashlib.sha256(b"abc").hexdigest()
    assert "hash_file failed" in capsys.readouterr().err


def test_whole_file_publish_falls_back_when_native_copy_fails(tmp_path, monkeypatch, capsys):
    repo = _repo(tmp_path)
    f = repo / "big.bin"
    data = b"x" * (core._INLINE_PUBLISH_MAX_BYTES + 10)
    f.write_bytes(data)
    patch_engine(monkeypatch, "_get_aether_core", lambda: RaisingCore())
    patch_engine(monkeypatch, "_native_threads_configured", False)
    patch_engine(monkeypatch, "configure_native_threads", lambda root: None)
    h = core.hash_and_publish_whole_file(repo, f)
    assert h == hashlib.sha256(data).hexdigest()
    assert (repo / ".av" / "objects" / h[:2] / h[2:]).read_bytes() == data
    assert "hash_and_copy failed" in capsys.readouterr().err
    assert not list((repo / ".av" / "objects").glob(".stage-tmp.*"))
    assert core.hash_and_publish_whole_file(repo, f) == h


class CopyingCore:
    def hash_and_copy(self, src, dst):
        data = Path(src).read_bytes()
        Path(dst).write_bytes(data)
        return hashlib.sha256(data).hexdigest()


def test_native_whole_file_publish_dedupes_and_publishes(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    f = repo / "big.bin"
    f.write_bytes(b"y" * (core._INLINE_PUBLISH_MAX_BYTES + 10))
    patch_engine(monkeypatch, "_get_aether_core", lambda: CopyingCore())
    patch_engine(monkeypatch, "_native_threads_configured", False)
    patch_engine(monkeypatch, "configure_native_threads", lambda root: None)
    h = core.hash_and_publish_whole_file(repo, f)
    obj = repo / ".av" / "objects" / h[:2] / h[2:]
    assert obj.exists()
    assert core.hash_and_publish_whole_file(repo, f) == h
    assert not list((repo / ".av" / "objects").glob(".stage-tmp.*"))


@pytest.mark.parametrize("name,flags", [("m.safetensors", set()), ("d.bin", {"chunk"})])
def test_staging_falls_back_to_whole_file_when_every_split_path_fails(tmp_path, monkeypatch, name, flags):
    repo = _repo(tmp_path)
    f = repo / name
    f.write_bytes(b"z" * (2 * 1024 * 1024))
    patch_engine(monkeypatch, "_get_aether_core", lambda: RaisingCore())
    patch_engine(monkeypatch, "_fused_staging_enabled", lambda: True)
    patch_engine(monkeypatch, "configure_native_threads", lambda root: None)
    result = _compute_stage_result(repo, 1024 * 1024, f, name, "artifact", None, flags)
    assert result["layers"] == [] and result["chunks"] == []
    assert "whole-file" in result["message"]


def test_staging_skips_unchanged_and_pointer_files(tmp_path):
    repo = _repo(tmp_path)
    f = repo / "a.py"
    f.write_text("x")
    meta = core.get_file_meta_safe(str(f))
    entry = {"size": meta["size"], "mtime_ns": meta["mtime_ns"]}
    assert _compute_stage_result(repo, 1 << 20, f, "a.py", "code", entry, set()) is None


def test_pending_queue_rejects_non_lists_and_keeps_remote_names(tmp_path):
    repo = _repo(tmp_path)
    (repo / ".av" / "pending_push").write_text('{"not": "a list"}')
    with pytest.raises(core.CorruptStateError):
        core.load_pending_push(repo)
    (repo / ".av" / "pending_push").unlink()
    core.queue_pending_push(repo, "a" * 64, "p/main", remote="backup")
    assert core.load_pending_push(repo)[0]["remote"] == "backup"


def test_env_snapshot_loader_rejects_non_objects(tmp_path):
    repo = _repo(tmp_path)
    path = core.env_snapshot_file(repo)
    path.write_text("[1]")
    assert core.load_env_snapshot(repo) is None
    path.write_text("{bad")
    assert core.load_env_snapshot(repo) is None


def test_version_falls_back_to_dev_in_the_envelope(monkeypatch):
    import python.av_cli._version as v

    monkeypatch.delattr(v, "__version__", raising=False)
    assert core.json_envelope("status", data={})["meta"]["version"] == "dev"


def test_status_reads_many_files_side_by_side_with_the_same_result(tmp_path, monkeypatch):
    from av_engine import observe, status
    from av_engine.index import Index
    from python.av_cli.main import cli
    from click.testing import CliRunner

    monkeypatch.chdir(tmp_path)
    run = CliRunner().invoke
    assert run(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    names = [f"f{number:02}.txt" for number in range(40)]
    for name in names:
        (tmp_path / name).write_text(name)
    assert run(cli, ["add", *names]).exit_code == 0
    (tmp_path / "f07.txt").write_text("changed, and longer")
    (tmp_path / "f31.txt").unlink()

    class Seen:
        def __init__(self):
            self.files = []

        def folder(self, *args):
            pass

        def file(self, path, meta):
            self.files.append(path)

    results = []
    for parallel_from in (1_000_000, 1):  # one at a time, then in parts
        monkeypatch.setattr(status, "_PARALLEL_STATS_FROM", parallel_from)
        seen = Seen()
        monkeypatch.setattr(observe, "observer", seen)
        results.append((status.compute_status(tmp_path, Index(tmp_path)), seen.files))
    assert results[0] == results[1]
    (staged, modified, deleted, _), files = results[1]
    assert modified == ["f07.txt"] and deleted == ["f31.txt"] and len(files) >= 39


def test_a_refusal_that_reaches_the_root_group_keeps_its_code_and_data(monkeypatch):
    import json

    import click
    from click.testing import CliRunner

    from av_cli.main import cli
    from av_core.errors import AVError

    @click.command("zz-refuses")
    def refuses():
        raise AVError("validation", "not like this", data={"field": "name"})

    monkeypatch.setitem(cli.commands, "zz-refuses", refuses)
    result = CliRunner().invoke(cli, ["--output", "json", "zz-refuses"])
    body = json.loads(result.output)
    assert result.exit_code == 15 and body["error"] == {"code": "validation", "message": "not like this", "data": {"field": "name"}}


def test_the_command_frame_gives_engine_names_on_demand_and_lists_them():
    assert "commit_staged" in dir(core) and "stage_math" in dir(core)
    assert core.stage_math.__name__.endswith("av_engine.stage_math")
    with pytest.raises(AttributeError, match="no_such_name"):
        core.no_such_name  # noqa: B018


def test_completion_lists_the_commands():
    import click

    from python.av_cli.main import cli

    offered = {item.value for item in cli.shell_complete(click.Context(cli, info_name="av"), "stat")}
    assert {"status", "stats"} <= offered
