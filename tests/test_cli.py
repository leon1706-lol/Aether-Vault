import json
import os

import pytest
from click.testing import CliRunner

from python.av_cli.main import cli
from python.av_cli.index import Index


def invoke(*args):
    return CliRunner().invoke(cli, list(args))


# ---------------------------------------------------------------------------
# av init
# ---------------------------------------------------------------------------

def test_init_creates_av_structure(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = invoke("init", "--mode", "local", "--yes", "--no-repl")
    assert result.exit_code == 0, result.output

    av_dir = tmp_path / ".av"
    assert (av_dir / "objects").is_dir()
    assert (av_dir / "refs" / "heads").is_dir()
    assert (av_dir / "commits").is_dir()
    assert av_dir.joinpath("HEAD").read_text().strip() == "ref: refs/heads/main"
    assert json.loads((av_dir / "config").read_text())["lfs_threshold_mb"] == 50
    assert json.loads((av_dir / "config").read_text())["login_mode"] == "local"


def test_init_twice_is_a_noop(repo):
    result = invoke("init", "--no-repl")
    assert result.exit_code == 0
    assert "already initialized" in result.output.lower()


def test_init_non_interactive_defaults_to_local(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = invoke("init", "--no-repl")
    assert result.exit_code == 0, result.output
    cfg = json.loads((tmp_path / ".av" / "config").read_text())
    assert cfg["login_mode"] == "local"


def test_init_enterprise_mode_falls_back_to_local_when_login_does_not_succeed(tmp_path, monkeypatch):
    """v1.3.3: `StubEnterpriseAuthProvider` (which printed 'coming soon' and always
    returned None) was replaced with a real `DeviceCodeEnterpriseAuthProvider` that
    actually attempts an SSO login against `http://localhost:8000` (the default when
    `--url` isn't given) — this test's own OLD assertion on that literal stub string is
    obsolete, not the fallback behavior itself, which is genuinely still real and still
    correct: whatever the real reason a real SSO login didn't complete (registry
    unreachable, OR reachable but has no SSO provider configured -- deliberately NOT
    asserted on which one, since a real dev stack can genuinely be up on localhost:8000
    in this environment, the exact hazard `conftest.py`'s own `unreachable_client`
    fixture docstring already documents for a different code path), `av init --mode
    enterprise` must still land safely in local mode, exactly like the stub used to."""
    monkeypatch.chdir(tmp_path)
    result = invoke("init", "--mode", "enterprise", "--no-repl")
    assert result.exit_code == 0, result.output
    cfg = json.loads((tmp_path / ".av" / "config").read_text())
    assert cfg["login_mode"] == "local"  # SSO login not completed -> falls back to local


# ---------------------------------------------------------------------------
# av init — Anonymous/Protected (--protected / --token)
# ---------------------------------------------------------------------------

def test_init_default_is_anonymous_no_token_saved(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = invoke("init", "--mode", "local", "--yes", "--no-repl")
    assert result.exit_code == 0, result.output
    cfg = json.loads((tmp_path / ".av" / "config").read_text())
    assert "remote_api_token" not in cfg


def test_init_protected_flag_generates_and_saves_a_token(tmp_path, monkeypatch):
    import python.av_cli.docker_runtime as docker_runtime_module
    import python.av_cli.main as main_module

    monkeypatch.chdir(tmp_path)
    (tmp_path / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    monkeypatch.setattr(main_module, "_find_source_root", lambda: tmp_path)
    monkeypatch.setattr(docker_runtime_module, "check_docker_running", lambda: docker_runtime_module.DockerCheckResult.RUNNING)
    monkeypatch.setattr(docker_runtime_module, "restart_service", lambda *a, **k: True)

    result = invoke("init", "--mode", "local", "--protected", "--no-repl")
    assert result.exit_code == 0, result.output
    assert "Token set:" in result.output

    cfg = json.loads((tmp_path / ".av" / "config").read_text())
    assert cfg.get("remote_api_token")
    assert cfg["remote_api_token"] in (tmp_path / ".env").read_text(encoding="utf-8")


def test_init_token_flag_validates_and_saves_without_touching_env(tmp_path, monkeypatch):
    from python.av_cli.client import VaultClient

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(VaultClient, "server_available", lambda self: True)
    monkeypatch.setattr(VaultClient, "fetch_all_refs", lambda self: {})

    result = invoke("init", "--mode", "local", "--token", "teammates-token", "--no-repl")
    assert result.exit_code == 0, result.output
    assert "Token saved" in result.output

    cfg = json.loads((tmp_path / ".av" / "config").read_text())
    assert cfg["remote_api_token"] == "teammates-token"
    assert not (tmp_path / ".env").exists()  # join-existing never writes .env


def test_init_token_flag_rejected_token_is_not_saved(tmp_path, monkeypatch):
    from python.av_cli.client import AuthenticationError, VaultClient

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(VaultClient, "server_available", lambda self: True)

    def fake_fetch_all_refs(self):
        raise AuthenticationError("nope")

    monkeypatch.setattr(VaultClient, "fetch_all_refs", fake_fetch_all_refs)

    result = invoke("init", "--mode", "local", "--token", "wrong-token", "--no-repl")
    assert result.exit_code == 0, result.output
    assert "rejected" in result.output.lower()

    cfg = json.loads((tmp_path / ".av" / "config").read_text())
    assert "remote_api_token" not in cfg


def test_init_token_flag_saves_anyway_when_server_unreachable(tmp_path, monkeypatch):
    from python.av_cli.client import VaultClient

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(VaultClient, "server_available", lambda self: False)

    result = invoke("init", "--mode", "local", "--token", "some-token", "--no-repl")
    assert result.exit_code == 0, result.output
    assert "could not reach" in result.output.lower()

    cfg = json.loads((tmp_path / ".av" / "config").read_text())
    assert cfg["remote_api_token"] == "some-token"


# ---------------------------------------------------------------------------
# av add
# ---------------------------------------------------------------------------

def test_add_stages_small_file_without_pointer(repo):
    (repo / "train.py").write_text("print('hi')")
    result = invoke("add", "train.py")
    assert result.exit_code == 0, result.output
    assert "Staged" in result.output
    assert not (repo / "train.py.av-pointer").exists()

    idx = Index(repo)
    assert idx.get_entry("train.py")["type"] == "code"
    assert idx.get_staged_entries()["train.py"]["staged"] is True


def test_add_large_file_creates_pointer(repo):
    invoke("config", "1")  # 1 MB LFS threshold

    big = repo / "weights.pt"
    big.write_bytes(b"x" * (2 * 1024 * 1024))  # 2 MB > 1 MB threshold

    result = invoke("add", "weights.pt")
    assert result.exit_code == 0, result.output
    assert (repo / "weights.pt.av-pointer").exists()

    idx = Index(repo)
    entry = idx.get_entry("weights.pt")
    assert entry["type"] == "artifact"
    obj_path = repo / ".av" / "objects" / entry["hash"][:2] / entry["hash"][2:]
    assert obj_path.exists()


def _make_safetensors(tensors: dict) -> bytes:
    """Builds a minimal valid safetensors blob: 8-byte LE header length + JSON header +
    data. Same format as tests/test_core.py's helper of the same name (kept duplicated
    here rather than imported across test modules, matching this file's existing
    self-contained-test convention)."""
    import json
    import struct

    header = {}
    offset = 0
    blobs = []
    for name, data in tensors.items():
        header[name] = {"dtype": "U8", "shape": [len(data)], "data_offsets": [offset, offset + len(data)]}
        offset += len(data)
        blobs.append(data)
    header_bytes = json.dumps(header).encode("utf-8")
    return struct.pack("<Q", len(header_bytes)) + header_bytes + b"".join(blobs)


def test_add_safetensors_skips_whole_file_copy_when_layers_split(repo):
    pytest.importorskip("aether_core")
    invoke("config", "1")  # 1 MB LFS threshold

    blob = _make_safetensors({"layer1": b"A" * (600 * 1024), "layer2": b"B" * (600 * 1024)})
    (repo / "model.safetensors").write_bytes(blob)

    result = invoke("add", "model.safetensors")
    assert result.exit_code == 0, result.output

    idx = Index(repo)
    entry = idx.get_entry("model.safetensors")
    assert entry["layers"], "expected layer-splitting to have produced layers"

    for layer in entry["layers"]:
        layer_obj = repo / ".av" / "objects" / layer["hash"][:2] / layer["hash"][2:]
        assert layer_obj.exists(), f"layer {layer['name']} object missing"

    # The whole-file blob must NOT be stored — storing it in addition to the layers would
    # defeat layer-dedup entirely (every fine-tune commit would re-store the full checkpoint
    # regardless of how many layers actually changed).
    whole_file_obj = repo / ".av" / "objects" / entry["hash"][:2] / entry["hash"][2:]
    assert not whole_file_obj.exists()


def test_checkout_reassembles_safetensors_from_layers(repo):
    pytest.importorskip("aether_core")
    invoke("config", "1")

    blob = _make_safetensors({"layer1": b"A" * (600 * 1024), "layer2": b"B" * (600 * 1024)})
    (repo / "model.safetensors").write_bytes(blob)
    invoke("add", "model.safetensors")
    invoke("commit", "-m", "v1")

    (repo / "model.safetensors").unlink()
    result = invoke("checkout", "main", "--force")
    assert result.exit_code == 0, result.output
    assert (repo / "model.safetensors").read_bytes() == blob

    # V1.6.0 (Probleme.md): checkout of a layer-split artifact must not re-store the
    # reassembled whole blob under its own hash in .av/objects.
    whole_hash = Index(repo).get_entry("model.safetensors")["hash"]
    assert not (repo / ".av" / "objects" / whole_hash[:2] / whole_hash[2:]).exists()


def test_doctor_does_not_flag_layered_artifact_as_orphaned(repo):
    pytest.importorskip("aether_core")
    invoke("config", "1")

    blob = _make_safetensors({"layer1": b"A" * (600 * 1024), "layer2": b"B" * (600 * 1024)})
    (repo / "model.safetensors").write_bytes(blob)
    invoke("add", "model.safetensors")

    result = invoke("doctor")
    assert result.exit_code == 0, result.output
    assert "missing their object" not in result.output
    assert "No orphaned pointer entries" in result.output


def test_doctor_detects_orphaned_layered_artifact_with_missing_layer(repo):
    pytest.importorskip("aether_core")
    invoke("config", "1")

    blob = _make_safetensors({"layer1": b"A" * (600 * 1024), "layer2": b"B" * (600 * 1024)})
    (repo / "model.safetensors").write_bytes(blob)
    invoke("add", "model.safetensors")

    idx = Index(repo)
    entry = idx.get_entry("model.safetensors")
    layer_hash = entry["layers"][0]["hash"]
    (repo / ".av" / "objects" / layer_hash[:2] / layer_hash[2:]).unlink()

    result = invoke("doctor")
    assert result.exit_code == 0, result.output
    assert "missing their object" in result.output
    assert "model.safetensors" in result.output


def test_add_unchanged_file_does_not_restage(repo):
    (repo / "train.py").write_text("print('hi')")
    invoke("add", "train.py")
    invoke("commit", "-m", "first")

    idx = Index(repo)
    assert idx.get_entry("train.py")["staged"] is False

    # Re-adding the same unchanged content must not flip staged back to True.
    result = invoke("add", "train.py")
    assert result.exit_code == 0
    idx = Index(repo)
    assert idx.get_entry("train.py")["staged"] is False


def test_add_noop_does_not_rewrite_index_file(repo):
    """A no-op `add` (nothing changed) must not touch .av/index at all.

    Re-hashing is already skipped via the size+mtime fast path; this checks the other half —
    that add() doesn't unconditionally call idx.save() even when zero entries changed.
    """
    (repo / "train.py").write_text("print('hi')")
    invoke("add", "train.py")
    invoke("commit", "-m", "first")

    index_path = repo / ".av" / "index"
    mtime_before = index_path.stat().st_mtime_ns

    result = invoke("add", "train.py")
    assert result.exit_code == 0
    assert index_path.stat().st_mtime_ns == mtime_before


# ---------------------------------------------------------------------------
# av file / .avignore
# ---------------------------------------------------------------------------

def test_file_avignore_writes_template(repo):
    result = invoke("file", "--avignore")
    assert result.exit_code == 0
    assert "Wrote" in result.output

    avignore_path = repo / ".avignore"
    assert avignore_path.exists()
    assert "venv/" in avignore_path.read_text()


def test_file_avignore_refuses_to_overwrite(repo):
    (repo / ".avignore").write_text("# my custom patterns\nmystuff/\n")
    result = invoke("file", "--avignore")
    assert result.exit_code == 0
    assert "already exists" in result.output.lower()
    assert "mystuff/" in (repo / ".avignore").read_text()


def test_file_with_no_flags_is_a_noop(repo):
    result = invoke("file")
    assert result.exit_code == 0
    assert "nothing to do" in result.output.lower()
    assert not (repo / ".avignore").exists()


def test_avignore_excludes_matching_dir_from_add_and_status(repo):
    (repo / ".avignore").write_text("venv/\n*.log\n")
    (repo / "venv").mkdir()
    (repo / "venv" / "site.py").write_text("ignored")
    (repo / "debug.log").write_text("ignored too")
    (repo / "real_code.py").write_text("print('keep me')")

    result = invoke("add", ".")
    assert result.exit_code == 0
    assert "venv" not in result.output
    assert "debug.log" not in result.output
    assert "real_code.py" in result.output

    status = invoke("status")
    assert "venv" not in status.output
    assert "debug.log" not in status.output


# ---------------------------------------------------------------------------
# av unstage
# ---------------------------------------------------------------------------

def test_unstage_with_nothing_staged(repo):
    result = invoke("unstage")
    assert result.exit_code == 0
    assert "nothing staged" in result.output.lower()


def test_unstage_new_file_makes_it_untracked_again(repo):
    (repo / "newfile.py").write_text("a = 1")
    invoke("add", "newfile.py")

    result = invoke("unstage")
    assert result.exit_code == 0
    assert "newfile.py" in result.output

    status = invoke("status")
    assert "Untracked files" in status.output
    assert "newfile.py" in status.output
    assert (repo / "newfile.py").read_text() == "a = 1"  # working tree untouched


def test_unstage_modified_tracked_file_shows_modified_again(repo):
    (repo / "train.py").write_text("v1")
    invoke("add", "train.py")
    invoke("commit", "-m", "first")

    (repo / "train.py").write_text("v2 dirty")
    invoke("add", "train.py")

    result = invoke("unstage")
    assert result.exit_code == 0

    status = invoke("status")
    assert "Changes not staged for commit" in status.output
    assert "train.py" in status.output
    assert (repo / "train.py").read_text() == "v2 dirty"  # working tree untouched


def test_unstage_single_path_leaves_others_staged(repo):
    (repo / "a.py").write_text("a")
    (repo / "b.py").write_text("b")
    invoke("add", "a.py", "b.py")

    result = invoke("unstage", "a.py")
    assert result.exit_code == 0

    idx = Index(repo)
    assert idx.get_entry("a.py") is None
    assert idx.get_entry("b.py")["staged"] is True

    status = invoke("status")
    assert "a.py" in status.output  # untracked again
    assert "b.py" in status.output  # still staged


def test_unstage_artifact_removes_pointer_sidecar(repo):
    invoke("config", "1")  # 1MB LFS threshold
    (repo / "weights.pt").write_bytes(b"x" * (2 * 1024 * 1024))
    invoke("add", "weights.pt")
    assert (repo / "weights.pt.av-pointer").exists()

    result = invoke("unstage")
    assert result.exit_code == 0
    assert not (repo / "weights.pt.av-pointer").exists()
    assert (repo / "weights.pt").exists()  # real artifact untouched


# ---------------------------------------------------------------------------
# av status
# ---------------------------------------------------------------------------

def test_status_clean_tree(repo):
    result = invoke("status")
    assert result.exit_code == 0
    assert "nothing to commit" in result.output.lower()


def test_status_reports_untracked_staged_modified(repo):
    (repo / "staged.py").write_text("a = 1")
    (repo / "modified.py").write_text("a = 1")
    invoke("add", "staged.py", "modified.py")
    invoke("commit", "-m", "baseline")

    # `modified.py` changes after the commit; `staged.py` stays staged again; `new.py` is untracked.
    invoke("add", "modified.py")  # nothing changed yet, no-op
    (repo / "modified.py").write_text("a = 2")
    (repo / "new.py").write_text("a = 3")
    (repo / "staged.py").write_text("a = 4")
    invoke("add", "staged.py")

    result = invoke("status")
    assert result.exit_code == 0
    assert "staged.py" in result.output
    assert "modified.py" in result.output
    assert "new.py" in result.output


# ---------------------------------------------------------------------------
# av commit
# ---------------------------------------------------------------------------

def test_commit_with_nothing_staged_is_noop(repo):
    result = invoke("commit", "-m", "empty")
    # v1.2.5: exit 11 (nothing_to_commit) via fail(), matching the documented exit-code
    # registry (previously exited 0 in both text and JSON mode — see tests/test_exit_codes.py
    # and development/Probleme.md).
    assert result.exit_code == 11
    assert "nothing to commit" in result.output.lower()
    assert list((repo / ".av" / "commits").iterdir()) == []


def test_commit_writes_commit_object_and_advances_ref(repo):
    (repo / "train.py").write_text("print('hi')")
    invoke("add", "train.py")
    result = invoke("commit", "-m", "first commit")
    assert result.exit_code == 0, result.output

    commit_hash = (repo / ".av" / "refs" / "heads" / "main").read_text().strip()
    assert commit_hash and commit_hash[:7] in result.output

    commit_file = repo / ".av" / "commits" / f"{commit_hash}.json"
    assert commit_file.exists()
    data = json.loads(commit_file.read_text())
    assert data["message"] == "first commit"
    assert "train.py" in data["tree"]


def test_commit_with_tags_and_metrics(repo):
    (repo / "train.py").write_text("print('hi')")
    invoke("add", "train.py")
    result = invoke("commit", "-m", "tagged", "--tag", "v1", "--metric", "sharpe=2.5")
    assert result.exit_code == 0, result.output

    commit_hash = (repo / ".av" / "refs" / "heads" / "main").read_text().strip()
    data = json.loads((repo / ".av" / "commits" / f"{commit_hash}.json").read_text())
    assert data["tags"] == ["v1"]
    assert data["metrics"] == {"sharpe": 2.5}

    registry = json.loads((repo / ".av" / "registry.json").read_text())
    assert registry["tags"] == ["v1"]
    assert registry["metrics"] == ["sharpe"]


def test_commit_queues_for_retry_instead_of_losing_it_when_token_is_rejected(repo, monkeypatch):
    # server_available() staying True doesn't mean this client's token is valid; an
    # AuthenticationError used to propagate straight out of `commit()`, skipping the
    # queue_pending_push() fallback and silently losing the commit instead of retrying it.
    from python.av_cli.client import AuthenticationError, VaultClient

    monkeypatch.setattr(VaultClient, "server_available", lambda self: True)
    monkeypatch.setattr(
        VaultClient, "batch_check_objects",
        lambda self, hashes: (_ for _ in ()).throw(AuthenticationError("nope")),
    )

    (repo / "train.py").write_text("print('hi')")
    invoke("add", "train.py")
    result = invoke("commit", "-m", "should be queued, not lost")
    assert result.exit_code == 0, result.output
    assert "queued for retry" in result.output.lower()

    commit_hash = (repo / ".av" / "refs" / "heads" / "main").read_text().strip()
    pending = json.loads((repo / ".av" / "pending_push").read_text())
    assert any(p["commit_hash"] == commit_hash for p in pending)


def test_commit_ref_race_attributes_the_winning_run_and_gives_remediation(repo, monkeypatch):
    # The commit-time ref race (a losing compare-and-swap on push) must attribute the
    # collision to the winning run with copy-paste remediation, not a generic message.
    from python.av_cli.client import RefRaceError, VaultClient

    # A prior commit tagged with a run — this is the "winner" the race will report.
    (repo / "winner.txt").write_text("w")
    invoke("add", "winner.txt")
    import os
    os.environ["AV_RUN_ID"] = "winning-run-42"
    try:
        invoke("commit", "-m", "winner commit")
    finally:
        del os.environ["AV_RUN_ID"]
    winner_hash = (repo / ".av" / "refs" / "heads" / "main").read_text().strip()

    monkeypatch.setattr(VaultClient, "server_available", lambda self: True)
    monkeypatch.setattr(VaultClient, "batch_check_objects", lambda self, hashes: set())
    monkeypatch.setattr(VaultClient, "upload_object", lambda self, *a, **k: True)
    monkeypatch.setattr(VaultClient, "push_commit", lambda self, data: True)

    def _raise_race(self, ref_name, commit_hash, expected_hash=None):
        raise RefRaceError(ref_name, winner_hash, expected_hash)

    monkeypatch.setattr(VaultClient, "update_ref", _raise_race)

    (repo / "loser.txt").write_text("l")
    invoke("add", "loser.txt")
    result = invoke("--output", "json", "commit", "-m", "loser commit")
    assert result.exit_code == 0, result.output  # queued is safe, not a failure
    env = json.loads(result.output)
    assert env["data"]["queued_reason"] == "ref_race"
    race = env["data"]["ref_race"]
    assert race["current"] == winner_hash
    assert race["current_run_id"] == "winning-run-42"
    assert race["remediation"] == ["av pull", "av push"]

    (repo / "loser2.txt").write_text("l2")
    invoke("add", "loser2.txt")
    text_result = invoke("commit", "-m", "another loser")
    assert "winning-run-42" in text_result.output


def test_flush_pending_push_preserves_queue_on_auth_failure(repo, monkeypatch):
    # Companion regression test: flush_pending_push() must not lose *other* already-queued
    # commits either when a bad/stale token is hit partway through retrying them.
    from python.av_cli.client import AuthenticationError, VaultClient
    import python.av_cli.main as main_module

    monkeypatch.setattr(VaultClient, "server_available", lambda self: True)

    # Queue two commits directly (bypassing a real push attempt) the same way commit() would
    # after a push failure, so flush_pending_push() has something to retry.
    for seed in ("a", "b"):
        commit_hash = "f" * 63 + seed
        (repo / ".av" / "commits" / f"{commit_hash}.json").write_text(
            json.dumps({"hash": commit_hash, "tree": {}, "message": "x", "author": "t"})
        )
        main_module.queue_pending_push(repo, commit_hash, None)

    monkeypatch.setattr(
        VaultClient, "push_commit",
        lambda self, data: (_ for _ in ()).throw(AuthenticationError("nope")),
    )

    client = VaultClient("http://localhost:8000", "irrelevant")
    with pytest.raises(AuthenticationError):
        main_module.flush_pending_push(repo, client)

    pending = json.loads((repo / ".av" / "pending_push").read_text())
    assert len(pending) == 2  # neither queued commit was dropped


# ---------------------------------------------------------------------------
# av checkout
# ---------------------------------------------------------------------------

def test_checkout_restores_previous_commit(repo):
    (repo / "model.txt").write_text("version 1")
    invoke("add", "model.txt")
    invoke("commit", "-m", "v1")
    commit1 = (repo / ".av" / "refs" / "heads" / "main").read_text().strip()

    (repo / "model.txt").write_text("version 2")
    invoke("add", "model.txt")
    invoke("commit", "-m", "v2")

    result = invoke("checkout", commit1)
    assert result.exit_code == 0, result.output
    assert (repo / "model.txt").read_text() == "version 1"


def test_checkout_refuses_with_uncommitted_changes_without_force(repo):
    (repo / "model.txt").write_text("version 1")
    invoke("add", "model.txt")
    invoke("commit", "-m", "v1")
    commit1 = (repo / ".av" / "refs" / "heads" / "main").read_text().strip()

    (repo / "model.txt").write_text("dirty, never committed")
    result = invoke("checkout", commit1)
    assert "Error" in result.output
    assert (repo / "model.txt").read_text() == "dirty, never committed"

    result = invoke("checkout", commit1, "--force")
    assert result.exit_code == 0, result.output
    assert (repo / "model.txt").read_text() == "version 1"


def test_checkout_accepts_short_hash_prefix(repo):
    (repo / "model.txt").write_text("version 1")
    invoke("add", "model.txt")
    invoke("commit", "-m", "v1")
    commit1 = (repo / ".av" / "refs" / "heads" / "main").read_text().strip()

    (repo / "model.txt").write_text("version 2")
    invoke("add", "model.txt")
    invoke("commit", "-m", "v2")

    result = invoke("checkout", commit1[:7])
    assert result.exit_code == 0, result.output
    assert (repo / "model.txt").read_text() == "version 1"
    head = (repo / ".av" / "HEAD").read_text().strip()
    assert head == commit1


def test_checkout_rejects_ambiguous_short_hash_prefix(repo):
    (repo / "model.txt").write_text("version 1")
    invoke("add", "model.txt")
    invoke("commit", "-m", "v1")

    commits_dir = repo / ".av" / "commits"
    real_commit = commits_dir / (
        (repo / ".av" / "refs" / "heads" / "main").read_text().strip() + ".json"
    )
    (commits_dir / ("deadbeef" + "0" * 56 + ".json")).write_text(real_commit.read_text())
    (commits_dir / ("deadbeef" + "1" * 56 + ".json")).write_text(real_commit.read_text())

    result = invoke("checkout", "deadbeef")
    assert result.exit_code != 0, result.output
    assert "ambiguous" in result.output.lower(), result.output


def test_checkout_of_unknown_commit_exits_non_zero(repo):
    result = invoke("checkout", "0" * 64)
    assert result.exit_code != 0, result.output


def test_checkout_refused_for_dirty_tree_exits_non_zero(repo):
    (repo / "model.txt").write_text("version 1")
    invoke("add", "model.txt")
    invoke("commit", "-m", "v1")
    commit1 = (repo / ".av" / "refs" / "heads" / "main").read_text().strip()
    (repo / "model.txt").write_text("dirty")
    assert invoke("checkout", commit1).exit_code != 0


def test_restore_writes_only_the_named_paths_and_keeps_head(repo):
    (repo / "pkg").mkdir()
    (repo / "pkg" / "weights.txt").write_text("v1")
    (repo / "other.txt").write_text("v1")
    invoke("add", "pkg", "other.txt")
    invoke("commit", "-m", "v1")
    commit1 = (repo / ".av" / "refs" / "heads" / "main").read_text().strip()

    (repo / "pkg" / "weights.txt").write_text("v2")
    (repo / "other.txt").write_text("v2")
    invoke("add", "pkg", "other.txt")
    invoke("commit", "-m", "v2")
    head_before = (repo / ".av" / "refs" / "heads" / "main").read_text()
    (repo / "other.txt").write_text("dirty, must survive")

    result = invoke("restore", "--source", commit1[:7], "pkg")
    assert result.exit_code == 0, result.output
    assert (repo / "pkg" / "weights.txt").read_text() == "v1"
    assert (repo / "other.txt").read_text() == "dirty, must survive"
    assert (repo / ".av" / "refs" / "heads" / "main").read_text() == head_before


def test_restore_of_a_path_missing_from_the_commit_writes_nothing(repo):
    (repo / "a.txt").write_text("v1")
    invoke("add", "a.txt")
    invoke("commit", "-m", "v1")
    commit1 = (repo / ".av" / "refs" / "heads" / "main").read_text().strip()
    (repo / "a.txt").write_text("v2")

    result = invoke("restore", "--source", commit1, "a.txt", "absent.txt")
    assert result.exit_code != 0, result.output
    assert (repo / "a.txt").read_text() == "v2"


def test_restore_of_unknown_commit_exits_non_zero(repo):
    (repo / "a.txt").write_text("v1")
    assert invoke("restore", "--source", "0" * 64, "a.txt").exit_code != 0


def test_status_keeps_a_tracked_file_under_a_gitignored_directory(repo):
    (repo / ".gitignore").write_text("ml/versions/\n")
    (repo / "ml" / "versions" / "x").mkdir(parents=True)
    (repo / "ml" / "versions" / "x" / "scaler.pkl").write_text("s")
    invoke("add", "ml/versions/x")
    invoke("commit", "-m", "candidate")

    from python.av_cli.core import Index, compute_status

    _, _, deleted, _ = compute_status(repo, Index(repo))
    assert "ml/versions/x/scaler.pkl" not in deleted
    assert (repo / ".av" / "index").exists()




# ---------------------------------------------------------------------------
# av doctor
# ---------------------------------------------------------------------------

def test_doctor_on_healthy_repo_reports_ok(repo):
    # No add/commit here: committing without a reachable server queues a pending-push
    # entry, which would make "No commits pending push" a false assertion.
    result = invoke("doctor")
    assert result.exit_code == 0, result.output
    assert "Repository found at" in result.output
    assert "missing repository structure" not in result.output.lower()
    assert "No orphaned pointer entries" in result.output
    assert "No commits pending push" in result.output
    assert "No *.tmp.* leftover files" in result.output


def test_doctor_reports_sha256_backend_when_native_core_loaded(repo):
    pytest.importorskip("aether_core")
    result = invoke("doctor")
    assert result.exit_code == 0, result.output
    assert "SHA-256 backend:" in result.output
    assert any(name in result.output for name in ("scalar", "sha-ni", "arm-sha2"))


def test_doctor_detects_orphaned_pointer(repo):
    invoke("config", "1")
    big = repo / "weights.pt"
    big.write_bytes(b"x" * (2 * 1024 * 1024))
    invoke("add", "weights.pt")

    idx = Index(repo)
    entry = idx.get_entry("weights.pt")
    obj_path = repo / ".av" / "objects" / entry["hash"][:2] / entry["hash"][2:]
    obj_path.unlink()  # simulate a lost/corrupted CAS object

    result = invoke("doctor")
    assert result.exit_code == 0
    assert "missing their object" in result.output
    assert "weights.pt" in result.output


def test_doctor_outside_repo_errors_cleanly(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = invoke("doctor")
    assert result.exit_code != 0
    assert "not an aether-vault repository" in result.output.lower()


def test_doctor_speed_prints_real_repo_timing_table(repo):
    result = invoke("doctor", "--speed")
    assert result.exit_code == 0, result.output
    assert "Speed diagnostics" in result.output
    assert "Index.load()" in result.output
    assert "load_config()" in result.output
    assert "iter_working_files()" in result.output
    assert "Storage stats" in result.output


def test_doctor_without_speed_has_no_speed_section(repo):
    result = invoke("doctor")
    assert result.exit_code == 0, result.output
    assert "Speed diagnostics" not in result.output


def test_doctor_fix_relinks_stale_pointer_when_object_intact(repo):
    invoke("config", "1")
    big = repo / "weights.pt"
    big.write_bytes(b"x" * (2 * 1024 * 1024))
    invoke("add", "weights.pt")

    idx = Index(repo)
    entry = idx.get_entry("weights.pt")
    idx.remove_entry("weights.pt")  # object + pointer file remain; only the index entry is lost

    result = invoke("doctor", "--fix")
    assert result.exit_code == 0, result.output
    assert "[FIXED]" in result.output
    assert "Re-linked weights.pt.av-pointer back into the index" in result.output

    restored = Index(repo).get_entry("weights.pt")
    assert restored is not None
    assert restored["hash"] == entry["hash"]


def test_doctor_fix_downloads_missing_object_from_server(repo, monkeypatch):
    invoke("config", "1")
    big = repo / "weights.pt"
    content = b"x" * (2 * 1024 * 1024)
    big.write_bytes(content)
    invoke("add", "weights.pt")

    idx = Index(repo)
    entry = idx.get_entry("weights.pt")
    obj_path = repo / ".av" / "objects" / entry["hash"][:2] / entry["hash"][2:]
    obj_path.unlink()  # simulate a lost/corrupted CAS object

    def fake_download(self, sha256_hash, dest_path):
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_bytes(content)
        return True

    import python.av_cli.main as main_module
    monkeypatch.setattr(main_module.VaultClient, "server_available", lambda self: True)
    monkeypatch.setattr(main_module.VaultClient, "download_object", fake_download)

    result = invoke("doctor", "--fix")
    assert result.exit_code == 0, result.output
    assert "[FIXED]" in result.output
    assert "by downloading its object from the remote" in result.output
    assert obj_path.exists()


def test_doctor_fix_cannot_recover_truly_missing_object(repo, monkeypatch):
    invoke("config", "1")
    big = repo / "weights.pt"
    big.write_bytes(b"x" * (2 * 1024 * 1024))
    invoke("add", "weights.pt")

    idx = Index(repo)
    entry = idx.get_entry("weights.pt")
    obj_path = repo / ".av" / "objects" / entry["hash"][:2] / entry["hash"][2:]
    obj_path.unlink()

    # Force "no server reachable" explicitly, since a real av_server happening to be up
    # on localhost:8000 would make this object recoverable and flip the assertions below.
    import python.av_cli.main as main_module
    monkeypatch.setattr(main_module.VaultClient, "server_available", lambda self: False)

    result = invoke("doctor", "--fix")
    assert result.exit_code == 0, result.output
    assert "[WARN]" in result.output
    assert "could not recover" in result.output
    assert "weights.pt" in result.output
    assert not obj_path.exists()


def test_doctor_fix_clears_tmp_leftovers(repo):
    tmp_file = repo / ".av" / "index.tmp.abcd1234"
    tmp_file.write_text("garbage")

    result = invoke("doctor", "--fix")
    assert result.exit_code == 0, result.output
    assert "[FIXED]" in result.output
    assert "Removed 1 leftover temp file" in result.output
    assert not tmp_file.exists()


def test_doctor_fix_clears_unrecoverable_pending_push_entries(repo):
    pending_path = repo / ".av" / "pending_push"
    pending_path.write_text(json.dumps([{"commit_hash": "deadbeef" * 8, "ref_name": "main"}]))

    result = invoke("doctor", "--fix")
    assert result.exit_code == 0, result.output
    assert "[FIXED]" in result.output
    assert "Cleared 1 unrecoverable pending-push entry" in result.output
    assert not pending_path.exists()  # save_pending_push removes the file once the queue is empty


def test_doctor_without_fix_only_warns(repo):
    tmp_file = repo / ".av" / "index.tmp.abcd1234"
    tmp_file.write_text("garbage")
    pending_path = repo / ".av" / "pending_push"
    pending_path.write_text(json.dumps([{"commit_hash": "deadbeef" * 8, "ref_name": "main"}]))

    result = invoke("doctor")
    assert result.exit_code == 0, result.output
    assert "[FIXED]" not in result.output
    assert tmp_file.exists()
    assert pending_path.exists()


def test_doctor_fix_dry_run_previews_without_modifying(repo):
    invoke("config", "1")
    big = repo / "weights.pt"
    big.write_bytes(b"x" * (2 * 1024 * 1024))
    invoke("add", "weights.pt")
    idx = Index(repo)
    entry = idx.get_entry("weights.pt")
    idx.remove_entry("weights.pt")  # stale pointer, object intact

    tmp_file = repo / ".av" / "index.tmp.abcd1234"
    tmp_file.write_text("garbage")
    pending_path = repo / ".av" / "pending_push"
    pending_path.write_text(json.dumps([{"commit_hash": "deadbeef" * 8, "ref_name": "main"}]))

    obj_path = repo / ".av" / "objects" / entry["hash"][:2] / entry["hash"][2:]
    assert obj_path.exists()
    before_index = (repo / ".av" / "index").read_bytes()
    before_pending = pending_path.read_bytes()
    before_tmp = tmp_file.read_bytes()

    result = invoke("doctor", "--fix", "--dry-run")
    assert result.exit_code == 0, result.output
    assert "[WOULD FIX]" in result.output
    assert "[FIXED]" not in result.output
    assert "(dry run" in result.output

    assert tmp_file.exists() and tmp_file.read_bytes() == before_tmp
    assert pending_path.exists() and pending_path.read_bytes() == before_pending
    assert (repo / ".av" / "index").read_bytes() == before_index
    assert obj_path.exists()


def test_doctor_dry_run_without_fix_is_a_noop(repo):
    result_plain = invoke("doctor")
    result_dry = invoke("doctor", "--dry-run")
    assert result_plain.exit_code == result_dry.exit_code == 0
    assert result_plain.output == result_dry.output


# ---------------------------------------------------------------------------
# av doctor --compose: legacy two-container compose -> consolidated one-container
# AV_ENGINE_ROLE=all migration tool. Doesn't need a repo -- a bare tmp_path compose file is enough.
# ---------------------------------------------------------------------------

_LEGACY_COMPOSE = """\
services:
  db:
    image: postgres:15-alpine
  aether-vault-server:
    image: ghcr.io/leon1706-lol/aether-vault-server:latest
    ports:
      - "8000:8000"
    environment:
      DATABASE_URL: postgresql+asyncpg://av_user:av_password@db:5432/aether_vault
      REDIS_URL: redis://redis:6379/0
    depends_on:
      - db
    volumes:
      - av-data:/data
    restart: unless-stopped
  aether-vault-webui:
    image: ghcr.io/leon1706-lol/aether-vault-webui:latest
    ports:
      - "3000:3000"
    environment:
      NEXT_PUBLIC_API_URL: http://localhost:8000
volumes:
  av-data:
"""


def _write_legacy_compose(tmp_path):
    p = tmp_path / "docker-compose.yml"
    p.write_text(_LEGACY_COMPOSE, encoding="utf-8")
    return p


def test_doctor_compose_dry_run_previews_without_touching_the_file(tmp_path):
    import yaml

    path = _write_legacy_compose(tmp_path)
    before = path.read_bytes()

    result = invoke("doctor", "--compose", str(path))
    assert result.exit_code == 0, result.output
    assert "[DRY RUN]" in result.output
    assert "Pass --write to apply" in result.output
    assert path.read_bytes() == before  # untouched

    rendered = yaml.safe_load(result.output.split(":\n", 1)[1].rsplit("\n\nPass", 1)[0])
    services = rendered["services"]
    assert "aether-vault-server" not in services and "aether-vault-webui" not in services
    engine = services["aether-vault-engine"]
    assert engine["environment"]["AV_ENGINE_ROLE"] == "${AV_ENGINE_ROLE:-all}"  # V1.6.3: .env-overridable
    assert engine["deploy"]["resources"]["limits"]["memory"] == "${AV_ENGINE_MEM_LIMIT:-768M}"
    assert engine["environment"]["DATABASE_URL"].startswith("postgresql+asyncpg://")
    assert engine["environment"]["NEXT_PUBLIC_API_URL"] == "http://localhost:8000"
    assert sorted(engine["ports"]) == ["3000:3000", "8000:8000"]
    assert engine["depends_on"] == ["db"]
    assert engine["volumes"] == ["av-data:/data"]
    assert engine["stop_grace_period"] == "30s"  # v1.2.5 default, carried forward
    assert services["db"]["image"] == "postgres:15-alpine"  # untouched sibling service


def test_doctor_compose_write_applies_the_rewrite_in_place(tmp_path):
    import yaml

    path = _write_legacy_compose(tmp_path)
    result = invoke("doctor", "--compose", str(path), "--write")
    assert result.exit_code == 0, result.output
    assert "Rewriting" in result.output

    rewritten = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert set(rewritten["services"]) == {"db", "aether-vault-engine"}


def test_doctor_compose_json_mode_reports_the_rewrite(tmp_path):
    path = _write_legacy_compose(tmp_path)
    result = invoke("--output", "json", "doctor", "--compose", str(path))
    assert result.exit_code == 0, result.output
    env = json.loads(result.output)
    assert env["ok"] is True
    assert env["data"]["mode"] == "compose_migrate"
    assert env["data"]["applied"] is False
    assert set(env["data"]["removed_services"]) == {"aether-vault-server", "aether-vault-webui"}
    assert env["data"]["added_service"] == "aether-vault-engine"
    assert "AV_ENGINE_ROLE: ${AV_ENGINE_ROLE:-all}" in env["data"]["rendered"]
    # JSON dry-run must not touch the file either.
    assert "aether-vault-server" in path.read_text(encoding="utf-8")


def test_doctor_compose_fails_cleanly_on_an_unrelated_compose_file(tmp_path):
    path = tmp_path / "docker-compose.yml"
    path.write_text("services:\n  redis:\n    image: redis:7\n", encoding="utf-8")
    before = path.read_bytes()

    result = invoke("doctor", "--compose", str(path))
    assert result.exit_code == 15  # validation
    assert "could not find both a legacy server AND webui service" in result.output
    assert path.read_bytes() == before


def test_doctor_compose_rejects_invalid_yaml(tmp_path):
    path = tmp_path / "docker-compose.yml"
    path.write_text("services: [this is not: valid: yaml", encoding="utf-8")
    result = invoke("doctor", "--compose", str(path))
    assert result.exit_code == 15
    assert "not valid YAML" in result.output


# ---------------------------------------------------------------------------
# av test
# ---------------------------------------------------------------------------
# The pytest invocation runs via subprocess.Popen (not .run) so output can stream live
# and feed the README test-badge update; these tests fake Popen accordingly.

def _fake_pytest_popen(returncode=0, summary="5 passed in 0.01s\n", captured_calls=None):
    """Build a fake replacement for subprocess.Popen that mimics just enough of the real
    interface for test_cmd's `for line in process.stdout: ...; process.wait()` loop."""
    def _popen(args, cwd=None, **kwargs):
        # **kwargs: the real Popen takes dozens of options and the code under test may add more.
        if captured_calls is not None:
            captured_calls.append({"args": args, "cwd": cwd, **kwargs})
        proc = type("FakePytestProcess", (), {})()
        proc.stdout = iter([summary])
        proc.returncode = returncode
        proc.wait = lambda: returncode
        return proc
    return _popen


def test_test_command_invokes_pytest(repo, monkeypatch):
    calls = []

    import python.av_cli.main as main_module
    monkeypatch.setattr(main_module.subprocess, "Popen", _fake_pytest_popen(captured_calls=calls), raising=False)
    monkeypatch.setattr(main_module, "_update_readme_test_badge", lambda *a, **k: None)

    result = invoke("test")
    assert result.exit_code == 0, result.output
    assert calls[0]["args"][1:3] == ["-m", "pytest"]
    assert calls[0]["args"][0].endswith(("python", "python.exe"))


def test_test_command_forwards_dash_k_and_cov(repo, monkeypatch):
    calls = []

    import python.av_cli.main as main_module
    monkeypatch.setattr(main_module.subprocess, "Popen", _fake_pytest_popen(captured_calls=calls), raising=False)
    monkeypatch.setattr(main_module, "_update_readme_test_badge", lambda *a, **k: None)

    result = invoke("test", "-k", "foo", "--cov")
    assert result.exit_code == 0, result.output
    assert "-k" in calls[0]["args"] and "foo" in calls[0]["args"]
    assert "--cov=python" in calls[0]["args"]


def test_test_command_workers_runs_parallel_then_serial(repo, monkeypatch):
    """V1.8.0: --workers N is one xdist pass over everything not marked `serial`, then the serial ones alone."""
    calls = []

    import python.av_cli.main as main_module
    monkeypatch.setattr(main_module.subprocess, "Popen", _fake_pytest_popen(captured_calls=calls), raising=False)
    monkeypatch.setattr(main_module, "_update_readme_test_badge", lambda *a, **k: None)

    result = invoke("test", "--workers", "3")
    assert result.exit_code == 0, result.output
    assert len(calls) == 2
    assert calls[0]["args"][-6:] == ["-n", "3", "--dist", "loadfile", "-m", "not serial"]
    assert calls[1]["args"][-2:] == ["-m", "serial"] and "-n" not in calls[1]["args"]


def _popen_calls(monkeypatch):
    import python.av_cli.main as main_module

    calls = []
    monkeypatch.setattr(main_module.subprocess, "Popen", _fake_pytest_popen(captured_calls=calls), raising=False)
    monkeypatch.setattr(main_module, "_update_readme_test_badge", lambda *a, **k: (_ for _ in ()).throw(AssertionError("badge touched")))
    return calls


def test_test_formal_selects_only_formal_files_and_leaves_the_badge(repo, monkeypatch):
    calls = _popen_calls(monkeypatch)
    assert invoke("test", "--formal").exit_code == 0
    paths = [a for a in calls[0]["args"] if a.startswith("tests/") or "test_formal_" in a]
    assert paths and all("test_formal_" in p for p in paths)


def test_test_meta_and_properties_select_their_files(repo, monkeypatch):
    calls = _popen_calls(monkeypatch)
    assert invoke("test", "--meta").exit_code == 0
    assert any(a.endswith("test_docs_links.py") for a in calls[0]["args"])
    calls.clear()
    assert invoke("test", "--properties").exit_code == 0
    assert any("test_properties_" in a for a in calls[0]["args"])


def test_test_where_lists_covering_files_and_runs_nothing(repo, monkeypatch):
    calls = _popen_calls(monkeypatch)
    result = invoke("test", "--where", "merge_base")
    assert result.exit_code == 0 and "test_formal_differential_merge_base.py" in result.output and calls == []


def test_test_repeat_stops_at_the_first_failure(repo, monkeypatch):
    import python.av_cli.main as main_module

    calls = []
    monkeypatch.setattr(main_module.subprocess, "Popen", _fake_pytest_popen(returncode=1, summary="1 failed\n", captured_calls=calls), raising=False)
    assert invoke("test", "--repeat", "5", "-k", "x").exit_code == 1
    assert len(calls) == 1
    calls.clear()
    monkeypatch.setattr(main_module.subprocess, "Popen", _fake_pytest_popen(captured_calls=calls), raising=False)
    assert invoke("test", "--repeat", "3", "-k", "x").exit_code == 0
    assert len(calls) == 3


def test_test_slowest_junitxml_and_light_hypothesis(repo, monkeypatch, tmp_path):
    calls = _popen_calls(monkeypatch)
    monkeypatch.delenv("HYPOTHESIS_PROFILE", raising=False)
    assert invoke("test", "-k", "x", "--slowest", "--junitxml", str(tmp_path / "j.xml"), "--light-hypothesis").exit_code == 0
    args = calls[0]["args"]
    assert "--durations=25" in args and str(tmp_path / "j.xml") in args
    import os
    assert os.environ["HYPOTHESIS_PROFILE"] == "light"
    monkeypatch.delenv("HYPOTHESIS_PROFILE")


def test_test_new_and_impacted_select_changed_test_files(repo, monkeypatch):
    from python.av_cli import cmd_devtools

    calls = _popen_calls(monkeypatch)
    monkeypatch.setattr(cmd_devtools, "_changed_files", lambda root: ["tests/test_cli.py", "python/av_cli/merge.py", "README.md"])
    assert invoke("test", "--new").exit_code == 0
    assert "tests/test_cli.py" in calls[0]["args"] and not any("merge_base" in a for a in calls[0]["args"])
    calls.clear()
    assert invoke("test", "--impacted").exit_code == 0
    assert "tests/test_cli.py" in calls[0]["args"] and any("test_formal_differential_merge.py" in a for a in calls[0]["args"])


def test_test_empty_selection_runs_nothing(repo, monkeypatch):
    from python.av_cli import cmd_devtools

    calls = _popen_calls(monkeypatch)
    monkeypatch.setattr(cmd_devtools, "_changed_files", lambda root: ["README.md"])
    result = invoke("test", "--impacted")
    assert result.exit_code == 0 and calls == []


def test_test_command_workers_and_lowmem_conflict(repo):
    assert invoke("test", "--workers", "2", "--lowmem").exit_code == 2


def test_resolve_test_workers(monkeypatch):
    import click
    from python.av_cli import cmd_devtools, machine, perfprofile

    monkeypatch.setattr(machine, "cpu_facts", lambda *a, **k: {"physical": 16})
    monkeypatch.setattr(machine, "total_ram_gb", lambda: 32.0)
    assert cmd_devtools.resolve_test_workers("auto") == 16
    monkeypatch.setattr(machine, "total_ram_gb", lambda: 7.9)  # RAM caps it: ~2 GB per worker
    assert cmd_devtools.resolve_test_workers("AUTO") == 3
    assert cmd_devtools.resolve_test_workers("4") == 4
    for bad in ("0", "many"):
        with pytest.raises(click.BadParameter):
            cmd_devtools.resolve_test_workers(bad)
    monkeypatch.setenv("AV_PROFILE", "workstation")
    perfprofile.reset_cache()
    monkeypatch.setattr(machine, "total_ram_gb", lambda: 32.0)
    try:
        assert cmd_devtools.resolve_test_workers(None) == 16  # the profile says auto
    finally:
        monkeypatch.delenv("AV_PROFILE")
        perfprofile.reset_cache()
    assert cmd_devtools.resolve_test_workers(None) == 1


def test_test_command_missing_tests_dir_gives_clear_error(repo, monkeypatch, tmp_path):
    fake_source_root = tmp_path / "no-tests-here"
    fake_source_root.mkdir()

    import python.av_cli.main as main_module
    monkeypatch.setattr(main_module, "_find_source_root", lambda: fake_source_root)

    result = invoke("test")
    assert result.exit_code != 0
    assert "development install" in result.output.lower()


def test_test_command_webui_runs_npm_test_after_pytest(repo, monkeypatch):
    pytest_calls = []
    run_calls = []

    class FakeCompleted:
        returncode = 0

    def fake_run(args, cwd=None):
        run_calls.append({"args": args, "cwd": cwd})
        return FakeCompleted()

    import python.av_cli.main as main_module
    monkeypatch.setattr(main_module.subprocess, "run", fake_run, raising=False)
    monkeypatch.setattr(main_module.subprocess, "Popen", _fake_pytest_popen(captured_calls=pytest_calls), raising=False)
    monkeypatch.setattr(main_module, "_update_readme_test_badge", lambda *a, **k: None)
    # Don't depend on this machine/CI runner actually having npm on PATH — fix the resolved
    # path so the test is deterministic either way.
    monkeypatch.setattr(main_module.shutil, "which", lambda name: r"C:\fake\npm.cmd")

    result = invoke("test", "--webui")
    assert result.exit_code == 0, result.output
    assert len(pytest_calls) == 1
    assert pytest_calls[0]["args"][1:3] == ["-m", "pytest"]
    assert len(run_calls) == 1
    assert run_calls[0]["args"] == [r"C:\fake\npm.cmd", "test"]
    assert str(run_calls[0]["cwd"]).endswith("webui")


def test_test_command_without_webui_only_runs_pytest(repo, monkeypatch):
    pytest_calls = []
    run_calls = []

    class FakeCompleted:
        returncode = 0

    def fake_run(args, cwd=None):
        run_calls.append(args)
        return FakeCompleted()

    import python.av_cli.main as main_module
    monkeypatch.setattr(main_module.subprocess, "run", fake_run, raising=False)
    monkeypatch.setattr(main_module.subprocess, "Popen", _fake_pytest_popen(captured_calls=pytest_calls), raising=False)
    monkeypatch.setattr(main_module, "_update_readme_test_badge", lambda *a, **k: None)

    result = invoke("test")
    assert result.exit_code == 0, result.output
    assert len(pytest_calls) == 1
    assert len(run_calls) == 0


def test_test_command_webui_combines_nonzero_exit_code(repo, monkeypatch):
    import python.av_cli.main as main_module
    monkeypatch.setattr(main_module.subprocess, "Popen", _fake_pytest_popen(returncode=0), raising=False)
    monkeypatch.setattr(main_module, "_update_readme_test_badge", lambda *a, **k: None)

    def fake_run(args, cwd=None):
        return type("FakeCompleted", (), {"returncode": 1})()  # npm test fails

    monkeypatch.setattr(main_module.subprocess, "run", fake_run, raising=False)
    monkeypatch.setattr(main_module.shutil, "which", lambda name: r"C:\fake\npm.cmd")

    result = invoke("test", "--webui")
    assert result.exit_code != 0


def test_test_command_webui_missing_webui_dir_gives_clear_error(repo, monkeypatch, tmp_path):
    fake_source_root = tmp_path / "no-webui-here"
    (fake_source_root / "tests").mkdir(parents=True)

    import python.av_cli.main as main_module
    monkeypatch.setattr(main_module, "_find_source_root", lambda: fake_source_root)
    monkeypatch.setattr(main_module.subprocess, "Popen", _fake_pytest_popen(), raising=False)
    monkeypatch.setattr(main_module, "_update_readme_test_badge", lambda *a, **k: None)
    monkeypatch.setattr(
        main_module.subprocess,
        "run",
        lambda args, cwd=None: type("FakeCompleted", (), {"returncode": 0})(),
        raising=False,
    )

    result = invoke("test", "--webui")
    assert result.exit_code != 0
    assert "development install" in result.output.lower()


def test_test_command_speed_runs_synthetic_probes_and_forwards_durations(repo, monkeypatch):
    pytest_calls = []
    run_calls = []

    class FakeCompleted:
        returncode = 0

    def fake_run(args, cwd=None):
        run_calls.append(args)
        return FakeCompleted()

    import python.av_cli.main as main_module
    monkeypatch.setattr(main_module.subprocess, "run", fake_run, raising=False)
    monkeypatch.setattr(main_module.subprocess, "Popen", _fake_pytest_popen(captured_calls=pytest_calls), raising=False)
    monkeypatch.setattr(main_module, "_update_readme_test_badge", lambda *a, **k: None)
    # Run with no real `av` on PATH, so the optional "av CLI, end-to-end" subsection is
    # skipped — this test is only about the internal synthetic probes and -k/--cov-style
    # flag forwarding to pytest, not the extra end-to-end subprocess timing.
    monkeypatch.setattr(main_module.shutil, "which", lambda name: None)

    result = invoke("test", "--speed")
    assert result.exit_code == 0, result.output
    assert len(pytest_calls) == 1  # pytest only — no av CLI found
    assert len(run_calls) == 0
    assert "--durations=20" in pytest_calls[0]["args"]
    assert "Speed check (synthetic fixtures)" in result.output
    assert "Index.save()" in result.output
    assert "Storage stats" in result.output
    assert "av CLI not found on PATH" in result.output


def test_test_command_speed_webui_runs_bench_after_npm_test(repo, monkeypatch):
    pytest_calls = []
    calls = []

    class FakeCompleted:
        returncode = 0

    def fake_run(args, cwd=None):
        calls.append({"args": args, "cwd": cwd})
        return FakeCompleted()

    import python.av_cli.main as main_module
    monkeypatch.setattr(main_module.subprocess, "run", fake_run, raising=False)
    monkeypatch.setattr(main_module.subprocess, "Popen", _fake_pytest_popen(captured_calls=pytest_calls), raising=False)
    monkeypatch.setattr(main_module, "_update_readme_test_badge", lambda *a, **k: None)
    fake_paths = {"npm": r"C:\fake\npm.cmd", "av": r"C:\fake\av.cmd"}
    monkeypatch.setattr(main_module.shutil, "which", lambda name: fake_paths.get(name))

    result = invoke("test", "--speed", "--webui")
    assert result.exit_code == 0, result.output
    assert len(pytest_calls) == 1
    # npm test, npm run bench, then av --version/init/add/commit for the end-to-end subsection
    assert len(calls) == 6
    assert calls[0]["args"] == [r"C:\fake\npm.cmd", "test"]
    assert calls[1]["args"] == [r"C:\fake\npm.cmd", "run", "bench"]
    assert calls[2]["args"] == [r"C:\fake\av.cmd", "--version"]
    assert calls[3]["args"][0] == r"C:\fake\av.cmd" and calls[3]["args"][1] == "init"
    assert calls[5]["args"][0] == r"C:\fake\av.cmd" and calls[5]["args"][1] == "commit"
    assert "Web UI speed bench" in result.output
    assert "Speed check (av CLI, end-to-end)" in result.output


_FAKE_BADGE_README = (
    '<img src="https://img.shields.io/badge/tests-161%2F164%20passing-brightgreen'
    '?style=flat-square&labelColor=1A1A1A" alt="161 of 164 tests passing">'
)


def test_update_readme_test_badge_leaves_the_badge_block_byte_identical(tmp_path, monkeypatch):
    """V1.9.0: the badge is a CI-fed Shields endpoint; only the prose counts are ever rewritten."""
    import python.av_cli.main as main_module
    (tmp_path / "README.md").write_text(_FAKE_BADGE_README, encoding="utf-8")
    monkeypatch.setattr(main_module, "_find_source_root", lambda: tmp_path)

    main_module._update_readme_test_badge(173, 0)
    main_module._update_readme_test_badge(170, 3)

    assert (tmp_path / "README.md").read_text(encoding="utf-8") == _FAKE_BADGE_README


def test_update_readme_test_badge_is_a_noop_without_a_parsed_total(tmp_path, monkeypatch):
    import python.av_cli.main as main_module
    (tmp_path / "README.md").write_text(_FAKE_BADGE_README, encoding="utf-8")
    monkeypatch.setattr(main_module, "_find_source_root", lambda: tmp_path)

    main_module._update_readme_test_badge(0, 0)

    assert (tmp_path / "README.md").read_text(encoding="utf-8") == _FAKE_BADGE_README


def test_update_readme_test_badge_also_syncs_prose_counts_and_tests_readme(tmp_path, monkeypatch):
    """v1.3.3.x: the badge used to be the ONLY thing this function kept honest — the
    module-table row, the Test Suite section's own prose, and tests/README.md's opening
    line were separate hand-typed numbers that silently drifted (found live: 492/492 vs
    a real collected count of 1,471 across 63 files). All four now come from one call."""
    import python.av_cli.main as main_module

    readme_text = (
        _FAKE_BADGE_README + "\n"
        '| `tests/` | ~950-test suite across 40+ files | [README](tests/README.md) |\n'
        "The full suite runs ~950 tests across 40+ files covering everything.\n"
    )
    (tmp_path / "README.md").write_text(readme_text, encoding="utf-8")
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    for i in range(3):
        (tests_dir / f"test_fake_{i}.py").write_text("", encoding="utf-8")
    (tests_dir / "README.md").write_text("Owns the suite: ~950 tests across 40+ files.\n", encoding="utf-8")
    monkeypatch.setattr(main_module, "_find_source_root", lambda: tmp_path)

    main_module._update_readme_test_badge(173, 0)

    readme_after = (tmp_path / "README.md").read_text(encoding="utf-8")
    assert "173-test suite across 3 files" in readme_after
    assert "173 tests across 3 files" in readme_after
    tests_readme_after = (tests_dir / "README.md").read_text(encoding="utf-8")
    assert "173 tests across 3 files" in tests_readme_after


def test_sync_readme_perf_ratio_rewrites_from_a_real_capture(tmp_path, monkeypatch):
    """Found live: README said '~15x slower than Git LFS' while the actual latest
    capture in development/BENCHMARKS.md put it at ~63x — nothing had ever re-derived
    README's copy of that ratio from a real benchmark run."""
    import python.av_cli.main as main_module
    from python.av_cli.cmd_devtools import _sync_readme_benchmark_table

    (tmp_path / "README.md").write_text(
        "- Perf #4 — ~15x slower than Git LFS at interpreter startup.\n"
        "| 4 | No-Op `status`/`add` | ~15x slower than Git LFS | open finding |\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(main_module, "_find_source_root", lambda: tmp_path)

    row = type("Row", (), {"operation": "re-add unchanged (60 files)", "values": {"av": 13023.1, "git-lfs": 206.0}})()
    result = type("Result", (), {"name": "noop_status_speed", "rows": [row]})()
    _sync_readme_benchmark_table([result])

    text = (tmp_path / "README.md").read_text(encoding="utf-8")
    assert text.count("~63x slower than Git LFS") == 2


def test_sync_readme_perf_ratio_leaves_readme_alone_without_a_real_git_lfs_number(tmp_path, monkeypatch):
    import python.av_cli.main as main_module
    from python.av_cli.cmd_devtools import _sync_readme_benchmark_table

    original = "- Perf #4 — ~15x slower than Git LFS at interpreter startup.\n"
    (tmp_path / "README.md").write_text(original, encoding="utf-8")
    monkeypatch.setattr(main_module, "_find_source_root", lambda: tmp_path)

    row = type("Row", (), {"operation": "re-add unchanged (60 files)", "values": {"av": 13023.1, "git-lfs": None}})()  # git-lfs not installed
    result = type("Result", (), {"name": "noop_status_speed", "rows": [row]})()
    _sync_readme_benchmark_table([result])

    assert (tmp_path / "README.md").read_text(encoding="utf-8") == original


def test_sync_readme_perf_ratio_flips_to_faster_when_av_wins(tmp_path, monkeypatch):
    """WS0.4: once av's no-op add beats Git LFS, the README sentence must flip from
    "slower" to "faster" instead of keeping stale wording forever."""
    import python.av_cli.main as main_module
    from python.av_cli.cmd_devtools import _sync_readme_benchmark_table

    (tmp_path / "README.md").write_text(
        "- Perf #4 — ~15x slower than Git LFS at interpreter startup.\n", encoding="utf-8",
    )
    monkeypatch.setattr(main_module, "_find_source_root", lambda: tmp_path)

    row = type("Row", (), {"operation": "re-add unchanged (60 files)", "values": {"av": 50.0, "git-lfs": 150.0}})()
    result = type("Result", (), {"name": "noop_status_speed", "rows": [row]})()
    _sync_readme_benchmark_table([result])

    text = (tmp_path / "README.md").read_text(encoding="utf-8")
    assert "~3x faster than Git LFS" in text


def test_test_command_updates_readme_badge_from_pytest_summary(tmp_path, monkeypatch):
    (tmp_path / "tests").mkdir()
    (tmp_path / "README.md").write_text(_FAKE_BADGE_README, encoding="utf-8")

    import python.av_cli.main as main_module
    monkeypatch.setattr(main_module, "_find_source_root", lambda: tmp_path)
    monkeypatch.setattr(
        main_module.subprocess,
        "Popen",
        _fake_pytest_popen(summary="2 failed, 171 passed, 5 skipped in 12.3s\n"),
        raising=False,
    )

    result = invoke("test")
    assert result.exit_code == 0, result.output  # the fake process's own returncode, not pytest's

    assert (tmp_path / "README.md").read_text(encoding="utf-8") == _FAKE_BADGE_README


def test_test_command_with_dash_k_does_not_touch_readme_badge(tmp_path, monkeypatch):
    (tmp_path / "tests").mkdir()
    (tmp_path / "README.md").write_text(_FAKE_BADGE_README, encoding="utf-8")

    import python.av_cli.main as main_module
    monkeypatch.setattr(main_module, "_find_source_root", lambda: tmp_path)
    monkeypatch.setattr(
        main_module.subprocess,
        "Popen",
        _fake_pytest_popen(summary="3 passed in 0.4s\n"),
        raising=False,
    )

    result = invoke("test", "-k", "foo")
    assert result.exit_code == 0, result.output

    # A -k-scoped run only exercises a subset of the suite — never let it overwrite the badge
    # with a misleadingly small total.
    assert (tmp_path / "README.md").read_text(encoding="utf-8") == _FAKE_BADGE_README


# ---------------------------------------------------------------------------
# av benchmark
# ---------------------------------------------------------------------------
# Mocks the module dispatch (importlib.import_module + module.run), not real subprocess
# work -- this suite only exercises av_cli's command surface, not bench_*.py's own timing logic.

class _FakeBenchModule:
    def __init__(self, name):
        self.name = name
        self.calls = []
        self.repeats = []

    def run(self, tool_order, repeat=1):
        self.calls.append(tool_order)
        self.repeats.append(repeat)
        from benchmarks.tool_runner import BenchmarkResult, Row, ToolStatus
        return BenchmarkResult(
            name=self.name,
            title=f"Fake {self.name}",
            description="fake",
            tool_order=tool_order,
            rows=[Row(operation="op", values={t: 1.0 for t in tool_order}, statuses={t: ToolStatus.AVAILABLE for t in tool_order})],
        )


def test_benchmark_command_missing_benchmarks_dir_gives_clear_error(repo, monkeypatch, tmp_path):
    fake_source_root = tmp_path / "no-benchmarks-here"
    fake_source_root.mkdir()

    import python.av_cli.main as main_module
    monkeypatch.setattr(main_module, "_find_source_root", lambda: fake_source_root)

    result = invoke("benchmark")
    assert result.exit_code != 0
    assert "development install" in result.output.lower()


def test_benchmark_command_only_filters_to_named_benchmarks(repo, monkeypatch):
    import python.av_cli.main as main_module

    imported = []

    def fake_import(name):
        imported.append(name)
        return _FakeBenchModule(name)

    monkeypatch.setattr(main_module.importlib, "import_module", fake_import)

    result = invoke("benchmark", "--only", "hashing_throughput")
    assert result.exit_code == 0, result.output
    assert imported == ["benchmarks.bench_hashing_throughput"]


def test_benchmark_command_runs_all_by_default(repo, monkeypatch):
    import python.av_cli.main as main_module

    imported = []
    monkeypatch.setattr(main_module.importlib, "import_module", lambda name: (imported.append(name), _FakeBenchModule(name))[1])

    result = invoke("benchmark")
    assert result.exit_code == 0, result.output
    assert len(imported) == len(main_module.BENCHMARK_NAMES)


def test_benchmark_command_rejects_unknown_only_name(repo):
    result = invoke("benchmark", "--only", "not_a_real_benchmark")
    assert result.exit_code != 0
    assert "unknown benchmark" in result.output.lower()


def test_benchmark_command_rejects_unknown_vs_tool(repo):
    result = invoke("benchmark", "--vs", "not-a-real-tool")
    assert result.exit_code != 0
    assert "unknown --vs tool" in result.output.lower()


def test_benchmark_command_vs_filters_competitor_tools(repo, monkeypatch):
    import python.av_cli.main as main_module

    modules = []

    def fake_import(name):
        m = _FakeBenchModule(name)
        modules.append(m)
        return m

    monkeypatch.setattr(main_module.importlib, "import_module", fake_import)

    result = invoke("benchmark", "--only", "hashing_throughput", "--vs", "git-lfs")
    assert result.exit_code == 0, result.output
    assert modules[0].calls == [["av", "git-lfs"]]


def test_benchmark_command_markdown_writes_file(repo, monkeypatch, tmp_path):
    import python.av_cli.main as main_module
    import benchmarks.tool_runner as tool_runner_module

    monkeypatch.setattr(main_module.importlib, "import_module", lambda name: _FakeBenchModule(name))
    # render_doc_header() shells out to detect real tool versions (slow, and mlflow can hang
    # under non-interactive invocation), so it's faked via the real module object rather
    # than monkeypatch's string-target form, which would call the patched import_module above.
    monkeypatch.setattr(tool_runner_module, "render_doc_header", lambda *a, **k: "# fake header\n\n")

    out_path = tmp_path / "BENCHMARKS.md"
    result = invoke("benchmark", "--only", "hashing_throughput", "--markdown", str(out_path))
    assert result.exit_code == 0, result.output
    assert out_path.exists()
    text = out_path.read_text()
    assert "# fake header" in text
    assert "Fake benchmarks.bench_hashing_throughput" in text


def test_benchmark_command_save_json_writes_a_snapshot(repo, monkeypatch, tmp_path):
    import python.av_cli.main as main_module
    monkeypatch.setattr(main_module.importlib, "import_module", lambda name: _FakeBenchModule(name))

    out_path = tmp_path / "snapshot.json"
    result = invoke("benchmark", "--only", "hashing_throughput", "--save-json", str(out_path))
    assert result.exit_code == 0, result.output
    assert out_path.exists()

    snapshot = json.loads(out_path.read_text())
    assert snapshot == {"benchmarks.bench_hashing_throughput": {"op": 1.0}}


def test_benchmark_command_baseline_exits_nonzero_on_a_real_regression(repo, monkeypatch, tmp_path):
    import python.av_cli.main as main_module

    class _RegressedBenchModule(_FakeBenchModule):
        def run(self, tool_order, repeat=1):
            self.calls.append(tool_order)
            from benchmarks.tool_runner import BenchmarkResult, Row, ToolStatus
            return BenchmarkResult(
                name=self.name,
                title=f"Fake {self.name}",
                description="fake",
                tool_order=tool_order,
                rows=[Row(operation="op", values={t: 100.0 for t in tool_order}, statuses={t: ToolStatus.AVAILABLE for t in tool_order})],
            )

    monkeypatch.setattr(main_module.importlib, "import_module", lambda name: _RegressedBenchModule(name))

    baseline_path = tmp_path / "baseline.json"
    baseline_path.write_text(json.dumps({"benchmarks.bench_hashing_throughput": {"op": 10.0}}))

    result = invoke("benchmark", "--only", "hashing_throughput", "--baseline", str(baseline_path))
    assert result.exit_code != 0
    assert "regress" in result.output.lower()


def test_benchmark_command_baseline_passes_when_nothing_regressed(repo, monkeypatch, tmp_path):
    import python.av_cli.main as main_module
    monkeypatch.setattr(main_module.importlib, "import_module", lambda name: _FakeBenchModule(name))

    baseline_path = tmp_path / "baseline.json"
    baseline_path.write_text(json.dumps({"benchmarks.bench_hashing_throughput": {"op": 1.0}}))

    result = invoke("benchmark", "--only", "hashing_throughput", "--baseline", str(baseline_path))
    assert result.exit_code == 0, result.output
    assert "no regressions" in result.output.lower()


def test_benchmark_command_accepts_gc_throughput_via_only(repo, monkeypatch):
    import python.av_cli.main as main_module

    imported = []
    monkeypatch.setattr(
        main_module.importlib, "import_module",
        lambda name: (imported.append(name), _FakeBenchModule(name))[1],
    )

    result = invoke("benchmark", "--only", "gc_throughput")
    assert result.exit_code == 0, result.output
    assert imported == ["benchmarks.bench_gc_throughput"]


def test_benchmark_command_defaults_repeat_to_three(repo, monkeypatch):
    import python.av_cli.main as main_module

    module = _FakeBenchModule("benchmarks.bench_hashing_throughput")
    monkeypatch.setattr(main_module.importlib, "import_module", lambda name: module)

    result = invoke("benchmark", "--only", "hashing_throughput")
    assert result.exit_code == 0, result.output
    assert module.repeats == [3]


def test_benchmark_command_repeat_flag_is_forwarded_to_every_benchmark_module(repo, monkeypatch):
    import python.av_cli.main as main_module

    module = _FakeBenchModule("benchmarks.bench_hashing_throughput")
    monkeypatch.setattr(main_module.importlib, "import_module", lambda name: module)

    result = invoke("benchmark", "--only", "hashing_throughput", "--repeat", "5")
    assert result.exit_code == 0, result.output
    assert module.repeats == [5]


def test_benchmark_command_tolerates_a_run_that_predates_the_repeat_parameter(repo, monkeypatch):
    """A benchmark module whose `run()` doesn't accept `repeat` (e.g. a storage-byte-count
    benchmark with nothing to average, or one not yet updated) must still work -- the
    TypeError from the mismatched call falls back to the old calling convention."""
    import python.av_cli.main as main_module

    class _OldStyleModule:
        def run(self, tool_order):
            from benchmarks.tool_runner import BenchmarkResult, Row, ToolStatus
            return BenchmarkResult(
                name="benchmarks.bench_hashing_throughput", title="Old", description="d",
                tool_order=tool_order,
                rows=[Row(operation="op", values={t: 1.0 for t in tool_order}, statuses={t: ToolStatus.AVAILABLE for t in tool_order})],
            )

    monkeypatch.setattr(main_module.importlib, "import_module", lambda name: _OldStyleModule())
    result = invoke("benchmark", "--only", "hashing_throughput")
    assert result.exit_code == 0, result.output


def test_benchmark_command_no_daemon_flag_sets_av_no_daemon_env(repo, monkeypatch):
    import python.av_cli.main as main_module

    monkeypatch.delenv("AV_NO_DAEMON", raising=False)
    module = _FakeBenchModule("benchmarks.bench_hashing_throughput")

    def fake_import(name):
        assert os.environ.get("AV_NO_DAEMON") == "1"  # already set by the time run() executes
        return module

    monkeypatch.setattr(main_module.importlib, "import_module", fake_import)
    try:
        result = invoke("benchmark", "--only", "hashing_throughput", "--no-daemon")
        assert result.exit_code == 0, result.output
    finally:
        os.environ.pop("AV_NO_DAEMON", None)


def test_benchmark_command_warns_when_av_no_daemon_leaks_in_from_the_shell(repo, monkeypatch):
    import python.av_cli.main as main_module

    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setattr(main_module.importlib, "import_module", lambda name: _FakeBenchModule(name))

    result = invoke("benchmark", "--only", "hashing_throughput")
    assert result.exit_code == 0, result.output
    assert "not the product default" in result.output.lower() or "warning" in result.output.lower()


def test_benchmark_command_markdown_includes_claim_summary(repo, monkeypatch, tmp_path):
    import python.av_cli.main as main_module
    import benchmarks.tool_runner as tool_runner_module

    monkeypatch.setattr(main_module.importlib, "import_module", lambda name: _FakeBenchModule(name))
    monkeypatch.setattr(tool_runner_module, "render_doc_header", lambda *a, **k: "# fake header\n\n")

    out_path = tmp_path / "BENCHMARKS.md"
    result = invoke("benchmark", "--only", "hashing_throughput", "--markdown", str(out_path))
    assert result.exit_code == 0, result.output
    text = out_path.read_text()
    assert "## Claim status" in text
    assert "Faster in every published domain:" in text


# ---------------------------------------------------------------------------
# av auth
# ---------------------------------------------------------------------------
# Docker itself is never touched here -- restart_service/check_docker_running are mocked.

def _sandbox_compose_dir(repo, monkeypatch):
    """`av auth set-token`/`clear` resolve a real compose file via _find_source_root() ->
    resolve_compose_file() and write a real .env next to it — without this, that would write
    into this *actual checkout's* docker-compose.yml directory (a real, dangerous side effect
    a manual run of these tests already caused once during development). Giving `repo` itself
    a dummy docker-compose.yml makes resolve_compose_file() treat it as the (fake) dev
    checkout, sandboxing every .env read/write to this test's own tmp_path.
    """
    import python.av_cli.main as main_module
    (repo / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    monkeypatch.setattr(main_module, "_find_source_root", lambda: repo)


def test_auth_set_token_generates_one_when_omitted(repo, monkeypatch):
    import python.av_cli.docker_runtime as docker_runtime_module
    import python.av_cli.main as main_module

    _sandbox_compose_dir(repo, monkeypatch)
    monkeypatch.setattr(docker_runtime_module, "check_docker_running", lambda: docker_runtime_module.DockerCheckResult.RUNNING)
    monkeypatch.setattr(docker_runtime_module, "restart_service", lambda *a, **k: True)

    result = invoke("auth", "set-token")
    assert result.exit_code == 0, result.output
    assert "Token set:" in result.output

    cfg = main_module.load_config(repo)
    assert cfg.get("remote_api_token")
    env_text = (repo / ".env").read_text(encoding="utf-8")
    assert cfg["remote_api_token"] in env_text


def test_auth_set_token_with_explicit_value(repo, monkeypatch):
    import python.av_cli.docker_runtime as docker_runtime_module
    import python.av_cli.main as main_module

    _sandbox_compose_dir(repo, monkeypatch)
    monkeypatch.setattr(docker_runtime_module, "check_docker_running", lambda: docker_runtime_module.DockerCheckResult.RUNNING)
    monkeypatch.setattr(docker_runtime_module, "restart_service", lambda *a, **k: True)

    result = invoke("auth", "set-token", "my-explicit-token")
    assert result.exit_code == 0, result.output

    cfg = main_module.load_config(repo)
    assert cfg["remote_api_token"] == "my-explicit-token"


def test_auth_set_token_restarts_the_server(repo, monkeypatch):
    import python.av_cli.docker_runtime as docker_runtime_module

    _sandbox_compose_dir(repo, monkeypatch)
    monkeypatch.setattr(docker_runtime_module, "check_docker_running", lambda: docker_runtime_module.DockerCheckResult.RUNNING)
    restart_calls = []
    monkeypatch.setattr(
        docker_runtime_module, "restart_service",
        lambda compose_file, service: (restart_calls.append(service), True)[1],
    )

    invoke("auth", "set-token", "a-token")
    assert restart_calls == ["aether-vault-engine"]


def test_auth_set_token_when_docker_not_running_warns_but_still_saves(repo, monkeypatch):
    import python.av_cli.docker_runtime as docker_runtime_module
    import python.av_cli.main as main_module

    _sandbox_compose_dir(repo, monkeypatch)
    monkeypatch.setattr(docker_runtime_module, "check_docker_running", lambda: docker_runtime_module.DockerCheckResult.NOT_RUNNING)

    result = invoke("auth", "set-token", "a-token")
    assert result.exit_code == 0, result.output
    assert "take effect next time" in result.output.lower()

    cfg = main_module.load_config(repo)
    assert cfg["remote_api_token"] == "a-token"


def test_auth_clear_removes_token_everywhere(repo, monkeypatch):
    import python.av_cli.docker_runtime as docker_runtime_module
    import python.av_cli.main as main_module

    _sandbox_compose_dir(repo, monkeypatch)
    monkeypatch.setattr(docker_runtime_module, "check_docker_running", lambda: docker_runtime_module.DockerCheckResult.RUNNING)
    monkeypatch.setattr(docker_runtime_module, "restart_service", lambda *a, **k: True)

    invoke("auth", "set-token", "a-token")
    result = invoke("auth", "clear")
    assert result.exit_code == 0, result.output
    assert "Anonymous" in result.output

    cfg = main_module.load_config(repo)
    assert "remote_api_token" not in cfg
    assert "AV_API_TOKEN" not in (repo / ".env").read_text(encoding="utf-8")


def test_auth_status_reports_anonymous_by_default(repo):
    result = invoke("auth", "status")
    assert result.exit_code == 0, result.output
    assert "Anonymous" in result.output


def test_auth_status_reports_protected_without_printing_the_token(repo, monkeypatch):
    import python.av_cli.docker_runtime as docker_runtime_module

    _sandbox_compose_dir(repo, monkeypatch)
    monkeypatch.setattr(docker_runtime_module, "check_docker_running", lambda: docker_runtime_module.DockerCheckResult.RUNNING)
    monkeypatch.setattr(docker_runtime_module, "restart_service", lambda *a, **k: True)

    invoke("auth", "set-token", "super-secret-value")
    result = invoke("auth", "status")
    assert result.exit_code == 0, result.output
    assert "Protected" in result.output
    assert "super-secret-value" not in result.output
    assert "alue" in result.output  # last 4 chars of the token are shown, masked


# ---------------------------------------------------------------------------
# av auth add-user / list-users / remove-user — per-user tokens
# ---------------------------------------------------------------------------
# Same sandbox convention as the single-token tests above: a dummy compose file makes
# resolve_compose_file() treat the tmp repo as the dev checkout, so every .env read/write
# lands in tmp_path.

def _stored_auth_users(repo):
    import json as json_module

    import python.av_cli.docker_runtime as docker_runtime_module

    raw = docker_runtime_module.read_env_token(repo / "docker-compose.yml", key="AV_AUTH_USERS")
    return json_module.loads(raw) if raw else {}


def test_auth_add_user_generates_and_stores_a_token(repo, monkeypatch):
    import python.av_cli.docker_runtime as docker_runtime_module

    _sandbox_compose_dir(repo, monkeypatch)
    monkeypatch.setattr(docker_runtime_module, "check_docker_running", lambda: docker_runtime_module.DockerCheckResult.RUNNING)
    monkeypatch.setattr(docker_runtime_module, "restart_service", lambda *a, **k: True)

    result = invoke("auth", "add-user", "alice")
    assert result.exit_code == 0, result.output
    assert "User 'alice' added" in result.output

    stored = _stored_auth_users(repo)
    generated = stored["alice"]
    assert len(generated) >= 32  # secrets.token_urlsafe(32) default
    # Token printed exactly once for sharing...
    assert generated in result.output


def test_auth_add_user_with_explicit_token(repo, monkeypatch):
    import python.av_cli.docker_runtime as docker_runtime_module

    _sandbox_compose_dir(repo, monkeypatch)
    monkeypatch.setattr(docker_runtime_module, "check_docker_running", lambda: docker_runtime_module.DockerCheckResult.RUNNING)
    monkeypatch.setattr(docker_runtime_module, "restart_service", lambda *a, **k: True)

    result = invoke("auth", "add-user", "bob", "bobs-fixed-token")
    assert result.exit_code == 0, result.output
    assert _stored_auth_users(repo) == {"bob": "bobs-fixed-token"}


def test_auth_add_user_merges_into_existing_map_and_restarts(repo, monkeypatch):
    import python.av_cli.docker_runtime as docker_runtime_module

    _sandbox_compose_dir(repo, monkeypatch)
    monkeypatch.setattr(docker_runtime_module, "check_docker_running", lambda: docker_runtime_module.DockerCheckResult.RUNNING)
    restart_calls = []
    monkeypatch.setattr(
        docker_runtime_module, "restart_service",
        lambda compose_file, service: (restart_calls.append(service), True)[1],
    )

    invoke("auth", "add-user", "alice", "tok-a")
    invoke("auth", "add-user", "bob", "tok-b")

    assert _stored_auth_users(repo) == {"alice": "tok-a", "bob": "tok-b"}
    assert restart_calls == ["aether-vault-engine", "aether-vault-engine"]


def test_auth_add_user_duplicate_warns_without_clobbering(repo, monkeypatch):
    import python.av_cli.docker_runtime as docker_runtime_module

    _sandbox_compose_dir(repo, monkeypatch)
    monkeypatch.setattr(docker_runtime_module, "check_docker_running", lambda: docker_runtime_module.DockerCheckResult.RUNNING)
    monkeypatch.setattr(docker_runtime_module, "restart_service", lambda *a, **k: True)

    invoke("auth", "add-user", "alice", "original-token")
    result = invoke("auth", "add-user", "alice", "replacement-token")
    assert result.exit_code == 0, result.output
    assert "already exists" in result.output
    assert _stored_auth_users(repo) == {"alice": "original-token"}


def test_auth_add_user_when_docker_not_running_warns_but_still_saves(repo, monkeypatch):
    import python.av_cli.docker_runtime as docker_runtime_module

    _sandbox_compose_dir(repo, monkeypatch)
    monkeypatch.setattr(docker_runtime_module, "check_docker_running", lambda: docker_runtime_module.DockerCheckResult.NOT_RUNNING)

    result = invoke("auth", "add-user", "carol", "carols-token")
    assert result.exit_code == 0, result.output
    assert "take effect next time" in result.output.lower()
    assert _stored_auth_users(repo) == {"carol": "carols-token"}


def test_auth_add_user_refuses_corrupted_json_in_env(repo, monkeypatch):

    _sandbox_compose_dir(repo, monkeypatch)
    (repo / ".env").write_text("AV_AUTH_USERS=not-json-at-all\n", encoding="utf-8")

    result = invoke("auth", "add-user", "alice", "tok-a")
    assert result.exit_code != 0
    assert "not valid JSON" in result.output
    # The broken line is left for the human to fix — no silent overwrite of unknown state.
    assert "AV_AUTH_USERS=not-json-at-all" in (repo / ".env").read_text(encoding="utf-8")


def test_auth_list_users_masks_tokens(repo, monkeypatch):

    _sandbox_compose_dir(repo, monkeypatch)

    invoke("auth", "add-user", "alice", "alice-super-long-token")
    result = invoke("auth", "list-users")
    assert result.exit_code == 0, result.output
    assert "alice" in result.output
    assert "oken" in result.output  # masked tail visible
    assert "alice-super-long-token" not in result.output  # never printed in full


def test_auth_list_users_reports_empty_map(repo, monkeypatch):
    _sandbox_compose_dir(repo, monkeypatch)

    result = invoke("auth", "list-users")
    assert result.exit_code == 0, result.output
    assert "No per-user tokens" in result.output


def test_auth_remove_user_revokes_only_that_user(repo, monkeypatch):
    import python.av_cli.docker_runtime as docker_runtime_module

    _sandbox_compose_dir(repo, monkeypatch)
    monkeypatch.setattr(docker_runtime_module, "check_docker_running", lambda: docker_runtime_module.DockerCheckResult.RUNNING)
    monkeypatch.setattr(docker_runtime_module, "restart_service", lambda *a, **k: True)

    invoke("auth", "add-user", "alice", "tok-a")
    invoke("auth", "add-user", "bob", "tok-b")
    result = invoke("auth", "remove-user", "alice")
    assert result.exit_code == 0, result.output
    assert "revoked" in result.output
    assert _stored_auth_users(repo) == {"bob": "tok-b"}


def test_auth_remove_last_user_removes_the_env_line(repo, monkeypatch):
    import python.av_cli.docker_runtime as docker_runtime_module

    _sandbox_compose_dir(repo, monkeypatch)
    monkeypatch.setattr(docker_runtime_module, "check_docker_running", lambda: docker_runtime_module.DockerCheckResult.RUNNING)
    monkeypatch.setattr(docker_runtime_module, "restart_service", lambda *a, **k: True)

    invoke("auth", "add-user", "solo", "solo-token")
    result = invoke("auth", "remove-user", "solo")
    assert result.exit_code == 0, result.output
    # Empty map drops the line entirely — compose interpolation stays "" (= Anonymous).
    assert "AV_AUTH_USERS" not in (repo / ".env").read_text(encoding="utf-8")


def test_auth_remove_unknown_user_warns(repo, monkeypatch):
    _sandbox_compose_dir(repo, monkeypatch)

    result = invoke("auth", "remove-user", "nobody")
    assert result.exit_code == 0, result.output
    assert "No such user 'nobody'" in result.output


def test_auth_add_user_with_expiry_shows_in_list(repo, monkeypatch):
    import json as json_mod

    _sandbox_compose_dir(repo, monkeypatch)
    import python.av_cli.docker_runtime as docker_runtime_module
    monkeypatch.setattr(docker_runtime_module, "check_docker_running", lambda: docker_runtime_module.DockerCheckResult.RUNNING)
    monkeypatch.setattr(docker_runtime_module, "restart_service", lambda *a, **k: True)

    result = invoke("auth", "add-user", "temp", "temp-tok", "--expires-in-days", "7")
    assert result.exit_code == 0, result.output
    assert "Expires:" in result.output

    env_text = (repo / ".env").read_text(encoding="utf-8")
    assert "temp-tok" in env_text and "expires_at" in env_text

    listing = invoke("--output", "json", "auth", "list-users")
    users = json_mod.loads(listing.output)["data"]["users"]
    temp_user = next(u for u in users if u["name"] == "temp")
    assert temp_user["expires_at"] is not None


def test_auth_rotate_preserves_expiry_and_invalidates_old_token(repo, monkeypatch):
    import json as json_mod

    _sandbox_compose_dir(repo, monkeypatch)
    import python.av_cli.docker_runtime as docker_runtime_module
    monkeypatch.setattr(docker_runtime_module, "check_docker_running", lambda: docker_runtime_module.DockerCheckResult.RUNNING)
    monkeypatch.setattr(docker_runtime_module, "restart_service", lambda *a, **k: True)

    invoke("auth", "add-user", "temp", "old-tok", "--expires-in-days", "30")
    result = invoke("--output", "json", "auth", "rotate", "--user", "temp")
    assert result.exit_code == 0, result.output
    env = json_mod.loads(result.output)
    new_token = env["data"]["token"]
    assert new_token != "old-tok"

    listing = json_mod.loads(invoke("--output", "json", "auth", "list-users").output)
    temp_user = next(u for u in listing["data"]["users"] if u["name"] == "temp")
    assert temp_user["expires_at"] is not None  # preserved across rotation


def test_auth_rotate_unknown_user_fails_validation(repo, monkeypatch):
    _sandbox_compose_dir(repo, monkeypatch)
    result = invoke("--output", "json", "auth", "rotate", "--user", "ghost")
    assert result.exit_code == 15, result.output


def test_auth_doctor_reports_anonymous_repo(repo, monkeypatch):
    import python.av_cli.client as client_module

    monkeypatch.setattr(client_module.VaultClient, "server_available", lambda self: False)
    result = invoke("--output", "json", "auth", "doctor")
    assert result.exit_code == 0, result.output
    import json as json_mod
    env = json_mod.loads(result.output)
    checks = {c["name"]: c for c in env["data"]["checks"]}
    assert checks["token_configured"]["ok"] is False
    assert checks["token_configured"]["fix"] == "av auth set-token <token>"


def test_auth_doctor_flags_rejected_token(repo, monkeypatch):
    import python.av_cli.client as client_module
    from python.av_cli.client import AuthenticationError

    _sandbox_compose_dir(repo, monkeypatch)
    import python.av_cli.docker_runtime as docker_runtime_module
    monkeypatch.setattr(docker_runtime_module, "check_docker_running", lambda: docker_runtime_module.DockerCheckResult.RUNNING)
    monkeypatch.setattr(docker_runtime_module, "restart_service", lambda *a, **k: True)
    invoke("auth", "set-token", "stale-token")

    monkeypatch.setattr(client_module.VaultClient, "server_available", lambda self: True)

    def _raise(self):
        raise AuthenticationError("nope")

    monkeypatch.setattr(client_module.VaultClient, "fetch_all_refs", _raise)

    result = invoke("--output", "json", "auth", "doctor")
    import json as json_mod
    env = json_mod.loads(result.output)
    checks = {c["name"]: c for c in env["data"]["checks"]}
    assert checks["token_authenticates"]["ok"] is False
    assert env["data"]["healthy"] is False


# ---------------------------------------------------------------------------
# main.run() — the console-script entry point wraps cli() with a one-shot
# auto-update check at process exit.
# ---------------------------------------------------------------------------

def _enable_auto_update_on_disk(monkeypatch, tmp_path) -> None:
    """`run()`'s finally now decides whether to even import `update_check` via a cheap raw
    read of the user config (V1.6.0, WS2.1) instead of always calling `maybe_auto_update()`
    and letting IT decide -- these tests exercise that call, so the on-disk flag it gates on
    must say yes first."""
    import python.av_cli.fsutil as fsutil_module

    monkeypatch.setattr(fsutil_module, "USER_CONFIG_DIR", tmp_path)
    (tmp_path / "config.json").write_text('{"auto_update": true}', encoding="utf-8")


def test_run_calls_maybe_auto_update_exactly_once_after_cli_exits(monkeypatch, tmp_path):
    import python.av_cli.main as main_module
    import python.av_cli.update_check as update_check_module

    _enable_auto_update_on_disk(monkeypatch, tmp_path)
    calls = []

    def fake_cli(*a, **k):
        raise SystemExit(0)

    monkeypatch.setattr(main_module, "cli", fake_cli)
    monkeypatch.setattr(update_check_module, "maybe_auto_update", lambda: calls.append(1))

    with pytest.raises(SystemExit):
        main_module.run()

    assert calls == [1]


def test_run_skips_maybe_auto_update_when_not_opted_in_on_disk(monkeypatch, tmp_path):
    """The common case: no user config at all (or `auto_update` false/absent) -- `run()`
    never even imports `update_check`, let alone calls into it."""
    import python.av_cli.fsutil as fsutil_module
    import python.av_cli.main as main_module
    import python.av_cli.update_check as update_check_module

    monkeypatch.setattr(fsutil_module, "USER_CONFIG_DIR", tmp_path)  # no config.json at all

    def fake_cli(*a, **k):
        raise SystemExit(0)

    calls = []
    monkeypatch.setattr(main_module, "cli", fake_cli)
    monkeypatch.setattr(update_check_module, "maybe_auto_update", lambda: calls.append(1))

    with pytest.raises(SystemExit):
        main_module.run()

    assert calls == []


def test_run_swallows_a_failing_auto_update_check_without_changing_exit_code(monkeypatch, tmp_path):
    import python.av_cli.main as main_module
    import python.av_cli.update_check as update_check_module

    _enable_auto_update_on_disk(monkeypatch, tmp_path)

    def fake_cli(*a, **k):
        raise SystemExit(3)

    def fake_maybe_auto_update():
        raise RuntimeError("network is down")

    monkeypatch.setattr(main_module, "cli", fake_cli)
    monkeypatch.setattr(update_check_module, "maybe_auto_update", fake_maybe_auto_update)

    with pytest.raises(SystemExit) as exc_info:
        main_module.run()

    assert exc_info.value.code == 3  # the real command's exit code is untouched


# ---------------------------------------------------------------------------
# CDC chunk dedup for opaque checkpoints (.pt/.pth/.ckpt)
# ---------------------------------------------------------------------------

def _chunk_roundtrip_repo(repo):
    """Seeds a repo with a deterministic 12 MB checkpoint staged as CDC chunks.

    12 MB (not smaller): the CDC hard cap (max_chunk=8 MB) then FORCES at least one
    boundary, so ">= 2 chunks" holds deterministically — random ~3 MB blobs occasionally
    produced a single chunk when no gear-hash mask fired inside [min, max], which made
    count assertions flaky.
    """
    pytest.importorskip("aether_core")
    invoke("config", "1")  # 1 MB LFS threshold
    import random

    rng = random.Random(101)
    blob = rng.randbytes(12 * 1024 * 1024)
    (repo / "checkpoint.pt").write_bytes(blob)
    return blob


def test_add_pt_file_chunks_instead_of_whole_blob(repo):
    import aether_core  # noqa: F401
    _chunk_roundtrip_repo(repo)

    result = invoke("add", "checkpoint.pt")
    assert result.exit_code == 0, result.output
    assert "(LFS," in result.output and "chunks)" in result.output

    idx = Index(repo)
    entry = idx.get_entry("checkpoint.pt")
    chunks = entry.get("chunks") or []
    assert len(chunks) >= 2
    # every chunk shard exists; the whole-file blob deliberately does not
    for c in chunks:
        assert (repo / ".av" / "objects" / c["hash"][:2] / c["hash"][2:]).exists()
    assert not (repo / ".av" / "objects" / entry["hash"][:2] / entry["hash"][2:]).exists()

    r = invoke("commit", "-m", "ckpt v1")
    assert r.exit_code == 0, r.output


def test_pt_readd_reuses_unchanged_chunks(repo):
    import aether_core  # noqa: F401
    _chunk_roundtrip_repo(repo)
    assert invoke("add", "checkpoint.pt").exit_code == 0
    assert invoke("commit", "-m", "v1").exit_code == 0

    before = {c["hash"] for c in Index(repo).get_entry("checkpoint.pt")["chunks"]}
    # mutate one region in the middle → most chunks must be reused
    data = bytearray((repo / "checkpoint.pt").read_bytes())
    data[len(data) // 2] ^= 0xFF
    (repo / "checkpoint.pt").write_bytes(bytes(data))

    assert invoke("add", "checkpoint.pt").exit_code == 0
    after_list = Index(repo).get_entry("checkpoint.pt")["chunks"]
    after = {c["hash"]: c for c in after_list}

    reused = before & set(after.keys())
    assert len(reused) >= len(before) - 2  # only chunks touching the edit may change
    assert len(after) >= len(before) - 1   # total size barely changed → similar count


def test_checkout_reassembles_chunked_checkpoint(repo):
    import aether_core  # noqa: F401
    blob = _chunk_roundtrip_repo(repo)
    assert invoke("add", "checkpoint.pt").exit_code == 0
    assert invoke("commit", "-m", "v1").exit_code == 0
    v1_hash = (repo / ".av" / "refs" / "heads" / "main").read_text().strip()

    # overwrite with a different checkpoint, commit, then go back
    (repo / "checkpoint.pt").write_bytes(os.urandom(3 * 1024 * 1024))
    invoke("add", "checkpoint.pt")
    assert invoke("commit", "-m", "v2").exit_code == 0

    (repo / "checkpoint.pt").unlink()
    result = invoke("checkout", v1_hash[:7], "--force")
    assert result.exit_code == 0, result.output
    assert (repo / "checkpoint.pt").read_bytes() == blob
    status = invoke("status")
    assert "Nothing to commit" in status.output

    # V1.6.0 (Probleme.md): checkout of a chunked artifact must not re-store the
    # reassembled whole blob under its own hash in .av/objects -- that duplicated the full
    # artifact's bytes on every restore, undoing the chunking's storage saving.
    whole_hash = Index(repo).get_entry("checkpoint.pt")["hash"]
    assert not (repo / ".av" / "objects" / whole_hash[:2] / whole_hash[2:]).exists()


def test_doctor_chunked_artifact_not_orphaned_but_missing_chunk_detected(repo):
    import aether_core  # noqa: F401
    _chunk_roundtrip_repo(repo)
    assert invoke("add", "checkpoint.pt").exit_code == 0

    # intact chunked artifact must NOT be flagged as orphaned
    ok_result = invoke("doctor")
    assert ok_result.exit_code == 0, ok_result.output
    assert "No orphaned pointer entries" in ok_result.output

    # deleting one chunk shard IS a detected, fixable problem
    chunks = Index(repo).get_entry("checkpoint.pt")["chunks"]
    victim = chunks[0]
    (repo / ".av" / "objects" / victim["hash"][:2] / victim["hash"][2:]).unlink()

    bad_result = invoke("doctor")
    assert "missing their object" in bad_result.output
    assert "checkpoint.pt" in bad_result.output


# ---------------------------------------------------------------------------
# .avattributes — per-path staging directives
# ---------------------------------------------------------------------------

def test_file_avattributes_scaffold_created_once(repo):
    result = invoke("file", "--avattributes")
    assert result.exit_code == 0, result.output
    assert "Wrote" in result.output
    attrs = repo / ".avattributes"
    assert attrs.exists()
    assert "# .avattributes" in attrs.read_text(encoding="utf-8")

    again = invoke("file", "--avattributes")
    assert "not overwriting" in again.output
    assert "Wrote" not in again.output


def test_attributes_no_chunk_disables_cdc_chunking(repo):
    pytest.importorskip("aether_core")
    (repo / ".avattributes").write_text("*.pt no-chunk\n", encoding="utf-8")
    blob = _chunk_roundtrip_repo(repo)

    assert invoke("add", "checkpoint.pt").exit_code == 0
    entry = Index(repo).get_entry("checkpoint.pt")
    assert not entry.get("chunks"), ".avattributes no-chunk must suppress CDC chunking"
    # whole-file blob stored instead
    assert (repo / ".av" / "objects" / entry["hash"][:2] / entry["hash"][2:]).exists()
    assert (repo / "checkpoint.pt").read_bytes() == blob


def test_attributes_no_layer_split_stores_safetensors_whole(repo):
    pytest.importorskip("aether_core")
    from tests.test_cli import _make_safetensors

    (repo / ".avattributes").write_text(
        "*.safetensors no-layer-split\n", encoding="utf-8"
    )
    invoke("config", "1")
    blob = _make_safetensors({"layer1": b"A" * (600 * 1024), "layer2": b"B" * (600 * 1024)})
    (repo / "model.safetensors").write_bytes(blob)

    result = invoke("add", "model.safetensors")
    assert result.exit_code == 0, result.output

    entry = Index(repo).get_entry("model.safetensors")
    assert not entry.get("layers"), "no-layer-split must suppress the safetensors split"
    # whole-file object present (split files deliberately omit it)
    obj = repo / ".av" / "objects" / entry["hash"][:2] / entry["hash"][2:]
    assert obj.exists() and obj.read_bytes() == blob


def test_attributes_pattern_scoping_last_match_wins(repo):
    from python.av_cli import attributes as attrs_mod

    rules = attrs_mod.load_attributes(repo)
    assert rules == []  # absent file → no rules, zero cost

    (repo / ".avattributes").write_text(
        "*.pt no-chunk\nmodels/*.pt\n", encoding="utf-8"  # second line matches but sets nothing
    )
    rules = attrs_mod.load_attributes(repo)
    assert attrs_mod.flags_for(rules, "checkpoint.pt") == {"no-chunk"}
    # models/ckpt.pt matched both lines; last match wins → flags cleared
    assert attrs_mod.flags_for(rules, "models/ckpt.pt") == set()
    assert attrs_mod.flags_for(rules, "other.bin") == set()


# ---------------------------------------------------------------------------
# av log
# ---------------------------------------------------------------------------

def test_log_lists_commits_newest_first(repo):
    (repo / "f.txt").write_text("1")
    invoke("add", "f.txt")
    invoke("commit", "-m", "first")
    (repo / "f.txt").write_text("2")
    invoke("add", "f.txt")
    invoke("commit", "-m", "second", "--tag", "rel")
    (repo / "f.txt").write_text("3")
    invoke("add", "f.txt")
    invoke("commit", "-m", "third")

    result = invoke("log")
    assert result.exit_code == 0, result.output
    lines = [ln for ln in result.output.splitlines() if ln.startswith("[")]
    assert len(lines) == 3
    assert "third" in lines[0]
    assert "second" in lines[1]
    assert "first" in lines[2]
    # decorations: HEAD + current branch annotate the tip; branch annotates every tip it owns
    assert "(HEAD, main)" in lines[0] or "(main, HEAD)" in lines[0]
    # only branch tips are decorated: the root commit has no annotation
    assert "(" not in lines[2]


def test_log_limit_and_empty_repo(repo):
    result = invoke("log")
    assert result.exit_code == 0, result.output
    assert "No commits yet" in result.output

    (repo / "f.txt").write_text("1")
    invoke("add", "f.txt")
    for i in range(4):
        (repo / "f.txt").write_text(str(i))
        invoke("add", "f.txt")
        invoke("commit", "-m", f"c{i}")
    result = invoke("log", "--limit", "2")
    assert result.exit_code == 0, result.output
    shown = [ln for ln in result.output.splitlines() if ln.startswith("[")]
    assert len(shown) == 2

    # Parse MESSAGES out of the bracketed lines instead of substring-matching them:
    # short hex-y messages ("c1") otherwise collide with random short displayed hashes.
    def _message_after_hash(line: str) -> str:
        rest = line.split("] ", 1)[1].strip()
        if rest.startswith("("):  # ref decoration, e.g. "(HEAD, main) c3"
            rest = rest.split(") ", 1)[1]
        return rest.strip()

    messages = [_message_after_hash(ln) for ln in shown]
    assert messages == ["c3", "c2"]


def test_log_branch_flag_and_bad_branch(repo):
    (repo / "f.txt").write_text("main-work")
    invoke("add", "f.txt")
    invoke("commit", "-m", "on main")
    hash_main = (repo / ".av" / "refs" / "heads" / "main").read_text().strip()

    invoke("branch", "feature")
    result = invoke("checkout", "feature")
    assert result.exit_code == 0, result.output
    (repo / "f.txt").write_text("feature-work")
    invoke("add", "f.txt")
    invoke("commit", "-m", "on feature")
    hash_feature = (repo / ".av" / "refs" / "heads" / "feature").read_text().strip()
    assert hash_feature != hash_main

    result = invoke("checkout", "main")
    assert result.exit_code == 0, result.output

    result = invoke("log", "--branch", "feature")
    assert result.exit_code == 0, result.output
    first_line = [ln for ln in result.output.splitlines() if ln.startswith("[")][0]
    assert "(feature)" in first_line or "feature" in first_line.split("(")[1]
    assert "on feature" in first_line
    # the walk follows shared history: main's commit appears as the parent
    assert "on main" in result.output

    result = invoke("log", "--branch", "nope")
    assert "No such branch" in result.output


def test_log_detached_head(repo):
    (repo / "f.txt").write_text("1")
    invoke("add", "f.txt")
    invoke("commit", "-m", "v1")
    h1 = (repo / ".av" / "refs" / "heads" / "main").read_text().strip()
    (repo / "f.txt").write_text("2")
    invoke("add", "f.txt")
    invoke("commit", "-m", "v2")

    result = invoke("checkout", h1[:7])
    assert result.exit_code == 0, result.output
    result = invoke("log", "--limit", "1")
    assert result.exit_code == 0, result.output
    assert "HEAD" in result.output.splitlines()[0]
    assert "(main)" not in result.output.splitlines()[0]


def test_version_flag_prints_and_exits_clean():
    """`av --version` (Probleme.md #77): the packaging smoke jobs were the first thing
    ever to invoke it, and it didn't exist. Must print an `av <version>` line and exit
    without touching any repo state."""
    result = invoke("--version")
    assert result.exit_code == 0, result.output
    out = result.output.strip()
    assert out.startswith("av ") and len(out) > 3


# --- V1.6.3: av test --lowmem ---------------------------------------------------------------

def test_test_command_lowmem_runs_the_file_per_process_runner_and_updates_the_badge(repo, monkeypatch):
    import python.av_cli.main as main_module
    from python.av_cli import lowmem_tests

    badge_calls = []
    monkeypatch.setattr(main_module, "_update_readme_test_badge", lambda p, f: badge_calls.append((p, f)))
    captured = {}

    def fake_run_lowmem(tests_dir, **kwargs):
        captured.update(kwargs)
        kwargs["echo"]("  tests/test_x.py   3 passed")
        return lowmem_tests.LowmemSummary(passed=3, failed=1, errors=1, files=[
            lowmem_tests.FileResult(path="tests/test_x.py", status="failed", passed=3, failed=1, errors=1, peak_rss_mb=88.0),
        ])

    monkeypatch.setattr(lowmem_tests, "run_lowmem", fake_run_lowmem)
    result = invoke("--output", "json", "test", "--lowmem", "--min-free-mb", "123")
    assert result.exit_code == 1, result.output
    data = json.loads(result.output)["data"]
    assert data["passed"] == 3 and data["failed"] == 2
    assert data["lowmem"]["min_free_mb"] == 123
    assert data["lowmem"]["files"][0]["peak_rss_mb"] == 88.0
    assert captured["min_free_mb"] == 123 and captured["k_expr"] is None
    assert badge_calls == [(3, 2)]


def test_test_command_lowmem_with_k_does_not_touch_the_badge(repo, monkeypatch):
    import python.av_cli.main as main_module
    from python.av_cli import lowmem_tests

    monkeypatch.setattr(main_module, "_update_readme_test_badge", lambda *a, **k: pytest.fail("badge touched"))
    monkeypatch.setattr(lowmem_tests, "run_lowmem",
                        lambda tests_dir, **kwargs: lowmem_tests.LowmemSummary(passed=1))
    result = invoke("test", "--lowmem", "-k", "something")
    assert result.exit_code == 0, result.output
    assert "low-memory mode" in result.output


def test_test_command_lowmem_rejects_webui_and_speed(repo):
    result = invoke("test", "--lowmem", "--webui")
    assert result.exit_code == 2
    assert "separate" in result.output


def test_sync_readme_perf_ratio_never_touches_other_benchmarks_rows(tmp_path, monkeypatch):
    """Real bug (V1.6.3, found live): the whole-file substitution also rewrote the Cold
    Clone row's '~3.6x faster than Git LFS' with the no-op ratio."""
    import python.av_cli.main as main_module
    from python.av_cli.cmd_devtools import _sync_readme_benchmark_table

    (tmp_path / "README.md").write_text(
        "| 4 | No-Op `status`/`add` | ~15x slower than Git LFS | open finding |\n"
        "| 5 | Cold Clone / First Pull | ~3.6x faster than Git LFS, ~2.2x faster than DVC | fresh |\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(main_module, "_find_source_root", lambda: tmp_path)
    row = type("Row", (), {"operation": "re-add unchanged (60 files)", "values": {"av": 400.0, "git-lfs": 200.0}})()
    result = type("Result", (), {"name": "noop_status_speed", "rows": [row]})()
    _sync_readme_benchmark_table([result])
    text = (tmp_path / "README.md").read_text(encoding="utf-8")
    assert "| 4 | No-Op `status`/`add` | ~2x slower than Git LFS |" in text
    assert "~3.6x faster than Git LFS, ~2.2x faster than DVC" in text
