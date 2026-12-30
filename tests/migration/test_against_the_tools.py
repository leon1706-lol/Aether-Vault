"""What Git, Git LFS and DVC themselves check out at each commit is what the migrated commit holds."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from av_cli.main import cli
from av_integrations.migration.state import State
from click.testing import CliRunner

pytestmark = pytest.mark.skipif(shutil.which("git") is None or shutil.which("git-lfs") is None, reason="needs git-lfs")

POINTER = b"version https://git-lfs.github.com/spec/v1"


def run(root: Path, *args: str) -> str:
    return subprocess.run(args, cwd=root, capture_output=True, text=True, check=True).stdout


def test_every_commit_holds_what_the_tools_check_out(tmp_path, monkeypatch):
    pytest.importorskip("dvc")
    monkeypatch.setenv("DVC_NO_ANALYTICS", "1")
    root, into = tmp_path / "source", tmp_path / "into"
    root.mkdir()
    git = ["git", "-c", "user.name=Bo", "-c", "user.email=bo@example.invalid"]
    dvc = [sys.executable, "-m", "dvc"]
    run(root, "git", "init", "-q")
    run(root, "git", "config", "core.autocrlf", "false")  # AV keeps the bytes Git stores, not a converted checkout
    run(root, "git", "lfs", "install", "--local")
    run(root, "git", "lfs", "track", "*.img")
    run(root, *dvc, "init", "-q")
    (root / "data").mkdir()
    revisions = []
    for number in (1, 2, 3):
        (root / "code.py").write_text(f"version = {number}\n")
        (root / "disk.img").write_bytes(bytes([number]) * 70_000)
        (root / "data" / "train.csv").write_bytes(b"a,b\n" + b"%d,2\n" % number * 500)
        (root / "data" / f"new-{number}.txt").write_bytes(b"%d" % number)
        run(root, *dvc, "add", "-q", "data")
        run(root, *git, "add", "-A")
        run(root, *git, "commit", "-qm", f"step {number}")
        revisions.append(run(root, "git", "rev-parse", "HEAD").strip())

    done = CliRunner().invoke(cli, ["--output", "json", "migrate", str(root), "--into", str(into), "--yes"])
    assert done.exit_code == 0, done.output
    identifier = json.loads(done.output.strip().splitlines()[-1])["data"]["id"]
    arrived = State(into, identifier).done_revisions()
    for revision in revisions:
        run(root, "git", "checkout", "-q", "-f", revision)
        run(root, "git", "lfs", "checkout")
        run(root, *dvc, "checkout", "-q", "-f")
        tools = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*")
                 if p.is_file() and p.relative_to(root).parts[0] not in (".git", ".dvc")}
        assert not any(data.startswith(POINTER) for data in tools.values())
        tree = json.loads((into / ".av" / "commits" / f"{arrived[revision]}.json").read_text("utf-8"))["tree"]
        for path in ("code.py", "disk.img", "data/train.csv", *(p for p in tools if p.startswith("data/"))):
            assert tree[path]["hash"] == hashlib.sha256(tools[path]).hexdigest(), (revision, path)
        assert sorted(p for p in tree if p.startswith("data/")) == sorted(p for p in tools if p.startswith("data/"))
