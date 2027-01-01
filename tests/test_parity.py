"""C1: the same fixture committed through the CLI, the SDK and the plugin seam yields the same tree, metrics, message and
run linkage -- one commit writer, three front doors."""
import json
import os
from pathlib import Path

import pytest
from click.testing import CliRunner

from av_sdk import Repo
from python.av_cli.main import cli

FILES = {"model.bin": bytes(range(256)) * 400, "notes/readme.txt": b"hello parity\n", "train.py": b"print('x')\n"}
METRICS = {"val_loss": 0.25, "step": 7}
MESSAGE = "parity commit"


def _write(root: Path) -> None:
    for rel, data in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)


def _init(root: Path) -> None:
    old = os.getcwd()
    os.chdir(root)
    try:
        assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    finally:
        os.chdir(old)


def _cli(root: Path, *args: str):
    old = os.getcwd()
    os.chdir(root)
    try:
        return CliRunner().invoke(cli, ["--output", "json", *args])
    finally:
        os.chdir(old)


def _head(root: Path) -> dict:
    ref = (root / ".av" / "refs" / "heads" / "main").read_text().strip()
    return json.loads((root / ".av" / "commits" / f"{ref}.json").read_text())


def _shape(commit: dict) -> dict:
    tree = {path: {"hash": e["hash"], "size": e.get("size"), "type": e.get("type")} for path, e in commit["tree"].items()}
    run_tags = [t for t in commit.get("tags", []) if t.startswith("run:")]
    return {"tree": tree, "metrics": commit.get("metrics"), "message": commit["message"],
            "parents": len(commit.get("parents") or []), "run_tagged": len(run_tags) == 1}


@pytest.fixture()
def repos(tmp_path, unreachable_client, monkeypatch):
    monkeypatch.delenv("AV_RUN_ID", raising=False)
    roots = {name: tmp_path / name for name in ("cli", "sdk", "plugin")}
    for root in roots.values():
        root.mkdir()
        _init(root)
        _write(root)
    return roots


def _commit_cli(root: Path) -> None:
    assert _cli(root, "run", "start", "parity").exit_code == 0
    assert _cli(root, "add", ".").exit_code == 0
    metric_args = [a for k, v in METRICS.items() for a in ("--metric", f"{k}={v}")]
    result = _cli(root, "commit", "-m", MESSAGE, "--no-upload", *metric_args)
    assert result.exit_code == 0, result.output


def _commit_sdk(root: Path) -> None:
    with Repo(str(root)) as repo:
        repo.run_start("parity")
        repo.add(".")
        repo.commit(MESSAGE, metrics=METRICS, no_upload=True)


def _commit_plugin(root: Path) -> None:
    from av_areas.runs.command.run import current_run_id
    from av_plugins._shared import commit_scoped

    assert _cli(root, "run", "start", "parity").exit_code == 0
    assert current_run_id(root)
    commit_scoped(root, [str(root / rel) for rel in FILES], MESSAGE, metrics=METRICS)


def test_cli_sdk_and_plugin_commits_agree(repos):
    _commit_cli(repos["cli"])
    _commit_sdk(repos["sdk"])
    _commit_plugin(repos["plugin"])
    shapes = {name: _shape(_head(root)) for name, root in repos.items()}
    assert shapes["cli"] == shapes["sdk"], "SDK commit differs from the CLI's"
    assert shapes["cli"] == shapes["plugin"], "plugin commit differs from the CLI's"
    assert shapes["cli"]["run_tagged"] and set(shapes["cli"]["tree"]) == set(FILES)
    assert shapes["cli"]["metrics"] == METRICS
