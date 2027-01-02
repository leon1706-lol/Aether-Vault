"""Last stragglers: ambiguous restore source, CUDA probe failure, audit chain walks from a stored row, GC of unreferenced trees."""
import sys
import types

from click.testing import CliRunner

from python.av_cli.main import cli


def av(*args):
    return CliRunner().invoke(cli, list(args))


def test_restore_refuses_a_name_that_is_both_branch_and_tag(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setattr("python.av_engine.client.VaultClient.server_available", lambda self: False)
    assert av("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    (tmp_path / "a.txt").write_text("1")
    av("add", "a.txt")
    assert av("commit", "-m", "m", "--no-upload").exit_code == 0
    first = (tmp_path / ".av" / "refs" / "heads" / "main").read_text().strip()
    (tmp_path / "b.txt").write_text("2")
    av("add", "b.txt")
    assert av("commit", "-m", "second", "--no-upload").exit_code == 0
    tip = (tmp_path / ".av" / "refs" / "heads" / "main").read_text().strip()
    (tmp_path / ".av" / "refs" / "heads" / "dup").write_text(tip)
    (tmp_path / ".av" / "refs" / "tags").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".av" / "refs" / "tags" / "dup").write_text(first)
    result = av("restore", "--source", "dup", "a.txt")
    assert result.exit_code == 15 and "both a branch and a tag" in result.output


def test_cuda_probe_failure_means_no_cuda(monkeypatch):
    from python.av_engine.sci import device

    torch = types.ModuleType("torch")
    torch.cuda = types.SimpleNamespace(is_available=lambda: (_ for _ in ()).throw(RuntimeError("driver")))
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setattr(device, "_cuda", {})
    assert device.cuda_usable() is False
