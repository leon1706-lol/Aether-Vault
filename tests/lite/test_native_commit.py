"""`av commit` in the native launcher writes what `_finalize_commit()` writes."""
from __future__ import annotations

import hashlib
import json
import shutil
import uuid

import pytest

from python.av_engine import journal
from python.av_cli import core
from python.av_core.signing import canonical_commit_bytes

from .registry import make_registry, registry  # noqa: F401 - fixtures
from .test_native_remote import env, pytestmark, run, snapshot, took_native  # noqa: F401 - env is a fixture
from _engine_patch import patch_engine  # noqa: E402

FLAGS = [["-m", "plain"],
         ["-m", "ünïcode \"quoted\" \\ message\nsecond line " + "é" * 90, "--tag", "best", "--tag", "v1 ü"],
         ["--message", "metrics", "--metric", "loss=0.25", "--metric", "lr=1e-07", "--metric", "step=12000",
          "--metric", "big=1e+22", "--metric", "neg=-0.5", "--metric", "one=1.0", "--no-upload"]]


def prepare(env, tmp_path, *, remote):
    repo = tmp_path / "repo"
    repo.mkdir()
    run(env, repo, "init", native=False)
    config = json.loads((repo / ".av" / "config").read_text())
    config["project_name"] = f"native-commit-{uuid.uuid4().hex[:10]}"
    (repo / ".av" / "config").write_text(json.dumps(config, indent=2))
    if remote:
        run(env, repo, "remote", "add", "origin", remote, native=False)
    (repo / "dir").mkdir()
    (repo / "dir" / "ü data.bin").write_bytes(uuid.uuid4().bytes * 1000)
    (repo / "code.py").write_text(f"print('{uuid.uuid4().hex}')\n")
    run(env, repo, "add", ".", native=False)
    run(env, repo, "commit", "-m", "base", "--no-upload", native=False)
    (repo / "code.py").write_text(f"print('{uuid.uuid4().hex}')\n")
    (repo / "extra.txt").write_bytes(uuid.uuid4().bytes)  # the test database outlives each registry
    run(env, repo, "add", ".", native=False)
    twin = tmp_path / "twin"
    shutil.copytree(repo, twin)
    return repo, twin


def head(repo) -> tuple[str, dict]:
    tip = (repo / ".av" / "refs" / "heads" / "main").read_text().strip()
    return tip, json.loads((repo / ".av" / "commits" / f"{tip}.json").read_bytes())


def comparable(repo, tip, commit) -> dict:
    """The repository with the commit's own id and time blanked out."""
    found = {}
    for rel, data in snapshot(repo).items():
        rel = rel.replace(tip, "<hash>")
        data = data.replace(tip.encode(), b"<hash>").replace(tip[:7].encode(), b"<short>")
        found[rel] = data.replace(commit["timestamp"].encode(), b"<time>")
    return found


@pytest.mark.parametrize("flags", FLAGS, ids=["plain", "text", "metrics"])
@pytest.mark.parametrize("remote", ["", "http://127.0.0.1:9"], ids=["local", "queued"])
@pytest.mark.parametrize("output", [[], ["--output", "json"]], ids=["text", "json"])
def test_the_commit_is_the_same_both_ways(env, tmp_path, flags, remote, output):
    if remote and "--no-upload" not in flags:
        flags = [*flags, "--no-upload"]
    repo, twin = prepare(env, tmp_path, remote=remote)
    n_out, trace = run(env, repo, *output, "commit", *flags)
    assert took_native(trace, "commit"), trace
    p_out, _ = run(env, twin, *output, "commit", *flags, native=False)
    n_tip, native = head(repo)
    p_tip, python = head(twin)
    # The id is the hash of the canonical payload, exactly as Python and the registry compute it.
    payload = {k: v for k, v in native.items() if k != "hash"}
    assert hashlib.sha256(canonical_commit_bytes(payload)).hexdigest() == n_tip == native["hash"]
    assert list(native) == list(python)
    assert n_out.replace(n_tip, "<hash>").replace(n_tip[:7], "<short>").replace(native["timestamp"], "<time>") \
        == p_out.replace(p_tip, "<hash>").replace(p_tip[:7], "<short>").replace(python["timestamp"], "<time>")
    a, b = comparable(repo, n_tip, native), comparable(twin, p_tip, python)
    assert sorted(a) == sorted(b)
    for rel in a:
        assert a[rel] == b[rel], (rel, a[rel], b[rel])
    # The journal it left is one Python reads, finds applied and can empty.
    assert journal.read(repo)[-1]["commit"]["hash"] == n_tip
    journal.checkpoint(repo)
    assert not journal.pending(repo) and head(repo)[0] == n_tip


def test_many_native_commits_then_push(env, registry, tmp_path):
    repo, _ = prepare(env, tmp_path, remote=registry.url)
    taken = 0
    for i in range(20):
        (repo / "code.py").write_text(f"print({i}, '{uuid.uuid4().hex}')\n")
        run(env, repo, "add", ".", native=False)
        _, trace = run(env, repo, "commit", "-m", f"step {i}", "--no-upload", "--metric", f"i={i}")
        taken += took_native(trace, "commit")
    assert taken >= 17  # every 16th record hands over to Python, which checkpoints
    out, _ = run(env, repo, "push", native=False)
    assert not (repo / ".av" / "pending_push").exists(), out
    run(env, tmp_path, "clone", json.loads((repo / ".av" / "config").read_text())["project_name"], "copy",
        "--remote-url", registry.url)
    assert head(tmp_path / "copy")[0] == head(repo)[0]


def test_commit_hands_anything_else_to_python(env, tmp_path):
    repo, _ = prepare(env, tmp_path, remote="http://127.0.0.1:9")
    _, trace = run(env, repo, "commit", "-m", "wants an upload")
    assert "handed to Python: an upload is wanted" in trace
    _, trace = run(env, repo, "commit", "-m", "nothing left", "--no-upload", code=11)
    assert "handed to Python: nothing is staged" in trace
    (repo / "code.py").write_text("changed\n")
    run(env, repo, "add", ".", native=False)
    _, trace = run(env, repo, "commit", "-m", "m", "--no-upload", "--metric", "note=fine")
    assert "handed to Python: a metric that is not a plain number" in trace


def test_the_extension_writer_matches_the_python_writer(tmp_path, monkeypatch):
    """`_finalize_commit()` with and without aether_core leaves the same repository."""
    if not hasattr(core._get_aether_core(), "persist_commit"):
        pytest.skip("aether_core is not built with the commit writer")
    from click.testing import CliRunner

    from python.av_cli.main import cli

    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setenv("AV_CLIENT_EDITION", "lite")  # no default remote
    made = tmp_path / "made"
    made.mkdir()
    monkeypatch.chdir(made)
    runner = CliRunner()
    assert runner.invoke(cli, ["init"]).exit_code == 0
    assert runner.invoke(cli, ["remote", "add", "origin", "http://127.0.0.1:9"]).exit_code == 0
    (made / "f.txt").write_text("content\n")
    assert runner.invoke(cli, ["add", "."]).exit_code == 0
    other = tmp_path / "other"
    shutil.copytree(made, other)
    results = []
    for repo, native in ((made, True), (other, False)):
        monkeypatch.chdir(repo)
        with monkeypatch.context() as patched:
            if not native:
                patch_engine(patched, "_persist_natively", lambda *a: False)
            assert runner.invoke(cli, ["commit", "-m", "m", "--no-upload", "--tag", "t"]).exit_code == 0
        results.append((repo, *head(repo)))
    a, b = (comparable(*r) for r in results)
    assert a == b


def test_checksum_lists_come_out_the_same_both_ways(env, tmp_path):
    repo, twin = prepare(env, tmp_path, remote="")
    size = 17 << 20  # over the limit for a list
    header = json.dumps({"w": {"dtype": "U8", "shape": [size], "data_offsets": [0, size]}}).encode()
    weights = len(header).to_bytes(8, "little") + header + bytes(range(256)) * (size // 256)
    listed = {**env, "AV_BLOCKLISTS": "on"}
    for each in (repo, twin):
        (each / "w.safetensors").write_bytes(weights)
        run(listed, each, "add", ".", native=False)
    _, trace = run(listed, repo, "commit", "-m", "weights")
    assert took_native(trace, "commit"), trace
    run(listed, twin, "commit", "-m", "weights", native=False)
    (_, native), (_, python) = head(repo), head(twin)
    assert native["tree"] == python["tree"] and '"blocks"' in json.dumps(native["tree"])
