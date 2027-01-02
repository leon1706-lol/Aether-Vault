"""Exports of a small real repository: Git has the same history and files, the folder has the same bytes."""
from __future__ import annotations

import sys
import hashlib
import importlib
import importlib.util
import json
import shutil
import subprocess

import pytest
from click.testing import CliRunner

from python.av_engine import fsutil
from python.av_areas.integrations.command import migrate_out as cmd_migrate_out
from python.av_cli.main import cli
from python.av_integrations.migration import export

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")

BIG = b"\x00weights" * 4000


@pytest.fixture(autouse=True)
def no_real_registry(tmp_path_factory, monkeypatch):
    """Own user folder, and a new repository names a closed port instead of the developer's registry."""
    monkeypatch.setattr(fsutil, "USER_CONFIG_DIR", tmp_path_factory.mktemp("user"))
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setenv("AV_AUTHOR", "Ada Lovelace <ada@example.invalid>")
    for root in ("av_cli", "python.av_cli"):
        core = importlib.import_module(f"{root}.core")

        def isolated(repo_root, extra_config=None, real=core._init_repo_structure):
            real(repo_root, {**(extra_config or {}), "remote_url": "http://127.0.0.1:9"})

        for name in ("core", "cmd_repo", "cmd_sync"):
            monkeypatch.setattr(importlib.import_module(f"{root}.{name}"), "_init_repo_structure", isolated)


def av(*args):
    result = CliRunner().invoke(cli, list(args))
    assert result.exit_code == 0, result.output
    return result.output


def git(root, *args):
    done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    monkeypatch.chdir(root)
    av("init", "--yes", "--no-repl", "--mode", "local")

    def commit(message, **files):
        for name, content in files.items():
            path = root / name.replace("__", "/")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            av("add", path.relative_to(root).as_posix())
        av("commit", "-m", message, "--no-upload")

    commit("first", **{"a.txt": b"one\n", "data__b b.txt": b"two\n"})
    av("tag", "v1")
    av("branch", "side")
    commit("second", **{"a.txt": b"one more\n", "weights.bin": BIG})
    av("switch", "side")
    commit("on the side", **{"side.txt": b"side\n"})
    av("switch", "main")
    av("merge", "side", "-m", "merged")
    av("tag", "v2", "-m", "release two")
    return root


def test_git_gets_every_commit_branch_and_tag(repo, tmp_path):
    out = tmp_path / "git"
    result = export.to_git(repo, out, lfs_from=1024)
    assert result["commits"] == 4 and result["large_files"] == 1
    assert result["branches"] == ["main", "side"] and result["tags"] == ["v1", "v2"]
    log = git(out, "log", "--all", "--format=%s|%an|%ae|%P").splitlines()
    assert len(log) == 4 and all("|Ada Lovelace|ada@example.invalid|" in line for line in log)
    merged = next(line for line in log if line.startswith("merged|"))
    assert len(merged.split("|")[3].split()) == 2
    assert git(out, "show", "v1:a.txt") == "one\n" and git(out, "show", "main:data/b b.txt") == "two\n"
    assert git(out, "cat-file", "-t", "v2").strip() == "tag" and git(out, "cat-file", "-t", "v1").strip() == "commit"
    pointer = git(out, "show", "main:weights.bin")
    oid = hashlib.sha256(BIG).hexdigest()
    assert pointer == f"version https://git-lfs.github.com/spec/v1\noid sha256:{oid}\nsize {len(BIG)}\n"
    assert (out / ".git" / "lfs" / "objects" / oid[:2] / oid[2:4] / oid).read_bytes() == BIG
    assert git(out, "show", "main:.gitattributes") == "weights.bin filter=lfs diff=lfs merge=lfs -text\n"
    assert "refs/av-export" not in git(out, "for-each-ref")
    assert (out / "side.txt").read_bytes() == b"side\n"


def test_the_same_history_again_gives_the_same_commits(repo, tmp_path):
    export.to_git(repo, tmp_path / "one")
    export.to_git(repo, tmp_path / "two")
    export.to_git(repo, tmp_path / "two", overwrite=True)
    assert git(tmp_path / "one", "rev-parse", "main", "side") == git(tmp_path / "two", "rev-parse", "main", "side")


def test_rules_of_the_tree_decide_what_is_large(repo, tmp_path, monkeypatch):
    (repo / ".gitattributes").write_bytes(b"# c\n*.txt filter=lfs -text\n/data/*.txt filter=lfs\n")
    av("add", ".gitattributes")
    av("commit", "-m", "rules", "--no-upload")
    out = tmp_path / "git"
    export.to_git(repo, out)
    assert git(out, "show", "main:a.txt").startswith("version https://git-lfs")
    assert git(out, "show", "main:data/b b.txt").startswith("version https://git-lfs")
    assert git(out, "show", "main:.gitattributes") == (repo / ".gitattributes").read_bytes().decode()


def test_a_folder_gets_one_version_with_its_hashes(repo, tmp_path):
    out = tmp_path / "plain"
    result = export.to_filesystem(repo, out, ref="v1")
    assert result["files"] == 2 and (out / "a.txt").read_bytes() == b"one\n"
    record = json.loads((out / "av-export.json").read_text(encoding="utf-8"))
    assert [f["path"] for f in record["files"]] == ["a.txt", "data/b b.txt"]
    for line in (out / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        digest, path = line.split("  ", 1)
        assert hashlib.sha256((out / path).read_bytes()).hexdigest() == digest


def test_what_is_refused(repo, tmp_path):
    used = tmp_path / "used"
    used.mkdir()
    (used / "keep").write_text("x")
    for kind, dest, said in (("git", used, "not empty"), ("git", used / "keep", "is a file"),
                             ("git", repo, "over the repository"), ("git", repo / ".av" / "x", "over the repository"),
                             ("svn", tmp_path / "n", "an export into a folder")):
        with pytest.raises(export.MigrationError, match=said):
            export.check(kind, repo, dest, overwrite=kind == "git" and dest == repo)
    (repo / "SHA256SUMS").write_text("mine")
    av("add", "SHA256SUMS")
    av("commit", "-m", "clash", "--no-upload")
    with pytest.raises(export.MigrationError, match="writes itself"):
        export.to_filesystem(repo, tmp_path / "f")
    (repo / ".av" / "commits" / f"{export.refs.resolve_rev(repo, 'v1')}.json").unlink()
    with pytest.raises(export.MigrationError, match="not here"):
        export.history(repo)


def test_failures_of_git_are_reported(repo, tmp_path, monkeypatch):
    monkeypatch.setattr(export.shutil, "which", lambda _name: None)
    with pytest.raises(export.MigrationError, match="needs `git`"):
        export.to_git(repo, tmp_path / "a")
    monkeypatch.undo()
    with pytest.raises(export.MigrationError, match="git frobnicate failed"):
        export._git(repo, "frobnicate")
    monkeypatch.setattr(export._Stream, "commit", lambda *_a: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        export.to_git(repo, tmp_path / "b")


def test_a_stream_git_cannot_read_is_an_error(repo, tmp_path, monkeypatch):
    def nonsense(stream, _data, _parents):
        stream.out.write(b"nonsense\n")
        return stream.mark()

    monkeypatch.setattr(export._Stream, "commit", nonsense)
    with pytest.raises(export.MigrationError, match="fast-import failed"):
        export.to_git(repo, tmp_path / "c")


def test_names_times_and_authors():
    assert export._person({"name": "Bo", "email": "bo@x"}, "2021-03-04T05:06:07+02:00") == b"Bo <bo@x> 1614827167 +0000"
    assert export._person("just a name", "2021-03-04T03:06:07") == b"just a name <> 1614827167 +0000"
    assert export._person(None, "2021-03-04T03:06:07Z") == b"unknown <> 1614827167 +0000"
    assert export._quoted('a "b" \\ c') == b'"a \\"b\\" \\\\ c"'


def test_the_command(repo, tmp_path):
    assert cmd_migrate_out.migrate_to.name == "to"
    out = tmp_path / "cmd"
    said = av("migrate", "to", "git", str(out), "--dry-run")
    assert "Not carried over: metrics" in said and "Would write 4" in said and not out.exists()
    assert "4 commit(s), 2 branch(es), 2 tag(s)" in av("migrate", "to", "git", str(out))
    assert "file(s) of commit" in av("migrate", "to", "filesystem", str(tmp_path / "f"))
    data = json.loads(av("--output", "json", "migrate", "to", "filesystem", str(tmp_path / "g")))["data"]
    assert data["dry_run"] is False and data["files"] == 4
    result = CliRunner().invoke(cli, ["migrate", "to", "git", str(out)])
    assert result.exit_code != 0 and "not empty" in result.output


def test_nothing_to_export_no_order_and_tags_without_a_branch(repo, tmp_path, monkeypatch):
    for branch in (repo / ".av" / "refs" / "heads").iterdir():
        branch.unlink()
    out = tmp_path / "tags-only"
    result = export.to_git(repo, out)
    assert result["branches"] == [] and git(out, "tag").split() == ["v1", "v2"]
    monkeypatch.setattr(export, "order_revisions", lambda _r: ([], "cycle: x"))
    with pytest.raises(export.MigrationError, match="cannot be ordered"):
        export.history(repo)
    monkeypatch.undo()
    empty = tmp_path / "empty"
    (empty / ".av").mkdir(parents=True)
    with pytest.raises(export.MigrationError, match="no commit"):
        export.check("git", empty, tmp_path / "x")



def test_dvc_gets_pointers_and_a_cache_the_real_tool_reads(repo, tmp_path):
    out = tmp_path / "dvc"
    big = bytes(range(256)) * 8192  # 2 MiB without a data suffix
    (repo / "data").mkdir(exist_ok=True)
    (repo / "data" / "table.csv").write_bytes(b"a,b\n1,2\n")
    (repo / "data" / "raw").write_bytes(big)
    (repo / "data" / ".gitignore").write_bytes(b"*.log")
    av("add", "."), av("commit", "-m", "data", "--no-upload")
    done = export.to_git(repo, out, dvc=True)
    assert done["data_files"] >= 2 and done["to"] == "dvc"
    assert (out / "data" / "table.csv.dvc").is_file() and not (out / "data" / "table.csv").exists()
    assert (out / "data" / ".gitignore").read_text().splitlines() == ["*.log", "/raw", "/table.csv"]
    if importlib.util.find_spec("dvc"):  # installed in the job that runs the integration tests
        pulled = subprocess.run([sys.executable, "-m", "dvc", "checkout"], cwd=out, capture_output=True, text=True)
        assert pulled.returncode == 0, pulled.stderr
        assert (out / "data" / "table.csv").read_bytes() == b"a,b\n1,2\n" and (out / "data" / "raw").read_bytes() == big
        assert git(out, "status", "--porcelain").strip() == ""


def test_dvc_leaves_what_a_pipeline_tracks_to_its_lock_file(repo, tmp_path):
    out = tmp_path / "dvc"
    (repo / "model.pt").write_bytes(b"weights")
    md5 = hashlib.md5(b"weights").hexdigest()
    (repo / "dvc.lock").write_bytes(f"schema: '2.0'\nstages:\n  train:\n    cmd: x\n    outs:\n    - path: model.pt\n"
                                    f"      md5: {md5}\n    - a-name\n".encode())
    av("add", "."), av("commit", "-m", "pipeline", "--no-upload")
    export.to_git(repo, out, dvc=True)
    assert not (out / "model.pt.dvc").exists() and not (out / "model.pt").exists()
    assert (out / ".dvc" / "cache" / "files" / "md5" / md5[:2] / md5[2:]).read_bytes() == b"weights"
