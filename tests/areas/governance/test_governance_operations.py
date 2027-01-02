"""The governance area through `operations.run` and the command line: the parts no older test reaches."""
from __future__ import annotations

import importlib
import json
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from av_areas.governance import area, contracts
from av_areas.governance.server.routes import compliance as compliance_routes
from av_areas.governance.service import archive, pack, signing
from av_cli.main import cli
from av_core import operations
from av_core.audit_chain import compute_chain_hash
from av_core.errors import AVError
from av_engine import remote


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    return tmp_path


class _Locked(RuntimeError):
    """What the registry client raises for a locked account."""

    av_code = "account_locked"


def _context(root=None, **extra):
    return operations.Context(root=root, extra=extra)


def _av(*args):
    return CliRunner().invoke(cli, list(args))


def _answer(monkeypatch, status=200, content=b"", raises=None):
    def send(*args, **kwargs):
        if raises:
            raise raises
        return SimpleNamespace(status_code=status, content=content, text="no", json=lambda: {})

    monkeypatch.setattr(remote, "send", send)


def _evidence(monkeypatch, tmp_path) -> bytes:
    monkeypatch.setenv("AV_AUDIT_SIGNING_KEY_PATH", str(tmp_path / "audit.pem"))
    row = {"id": 1, "ts": "2027-01-01T00:00:00", "username": "a", "action": "x", "project_id": None,
           "status_code": 200, "details": None, "prev_hash": None}
    row["chain_hash"] = compute_chain_hash(None, row["ts"], "a", "x", None, 200, None)
    return compliance_routes.seal({
        "summary.json": json.dumps({"workspace": "w", "generated_at": "2027-01-01T00:00:00"}).encode(),
        "audit.jsonl": (json.dumps(row) + "\n").encode()})


def test_every_operation_of_the_area_names_its_effects():
    assert area.AREA.edition == "main"
    assert [c.edition for c in area.AREA.commands if c.name == "verify"] == ["lite"]
    for operation in area.AREA.operations:
        assert operation.id.startswith("governance.") and operation.effects


@pytest.mark.parametrize("old, new", [
    ("av_cli.cmd_admin", "av_areas.governance.command.admin"),
    ("av_cli.cmd_audit", "av_areas.governance.command.audit"),
    ("av_cli.cmd_compliance", "av_areas.governance.command.compliance"),
    ("av_cli.cmd_hold", "av_areas.governance.command.hold"),
    ("av_cli.cmd_registry", "av_areas.governance.command.registry"),
    ("av_cli.cmd_secrets", "av_areas.governance.command.secrets"),
    ("av_cli.cmd_trash", "av_areas.governance.command.trash"),
    ("av_cli.audit_chain_verify", "av_areas.governance.rules"),
    ("av_cli.compliance_verify", "av_areas.governance.service.pack"),
    ("av_cli.backup_security", "av_core.sealing"),
    ("av_server.compliance", "av_areas.governance.server.routes.compliance"),
])
def test_the_1_16_names_are_the_same_modules(old, new):
    assert importlib.import_module(old) is importlib.import_module(new)


def test_a_pack_is_fetched_checked_written_and_checked_again(repo, monkeypatch, tmp_path):
    data = _evidence(monkeypatch, tmp_path)
    _answer(monkeypatch, content=data)
    out = tmp_path / "evidence.zip"
    made = _av("compliance", "export", "-o", str(out))
    assert made.exit_code == 0 and "1 audit entries" in made.output and out.read_bytes() == data
    seen = _av("compliance", "verify", str(out))
    assert "Intact: 1 audit entries" in seen.output and "compare it with the registry's key" in seen.output
    public = pack.verify(contracts.VerifyPack(str(out)), _context())["public_key"]
    assert "compare" not in _av("compliance", "verify", str(out), "--public-key", public).output
    assert json.loads(_av("--output", "json", "compliance", "verify", str(out)).output)["data"]["ok"]
    out.write_bytes(data[:10] + bytes([data[10] ^ 1]) + data[11:])
    changed = _av("compliance", "verify", str(out))
    assert changed.exit_code == 15 and "Verification failed" in changed.output


@pytest.mark.parametrize("answer, code", [
    ({"status": 403}, "scope_denied"),
    ({"status": 500}, "validation"),
    ({"raises": OSError("down")}, "unreachable_queued"),
    ({"raises": _Locked("locked")}, "account_locked"),
])
def test_a_pack_that_cannot_be_fetched_says_why(repo, monkeypatch, tmp_path, answer, code):
    _answer(monkeypatch, **answer)
    with pytest.raises(AVError) as refused:
        pack.export(contracts.ExportPack(str(tmp_path / "e.zip")), _context(repo))
    assert refused.value.code == code and not (tmp_path / "e.zip").exists()


def test_without_keys_there_is_nothing_to_show_or_to_rotate(repo):
    for verb in (["fingerprint"], ["rotate", "--yes"]):
        refused = _av("registry", "keys", *verb)
        assert refused.exit_code == 15, refused.output


def test_an_imported_commit_is_checked_without_a_note_hook(repo, monkeypatch):
    commit = {"hash": "h", "author": "ann", "signature": {"sig": "s", "public_key": "p"},
              "imported_from": {"platform": "dvc"}}
    monkeypatch.setattr(signing, "_commit", lambda root, commit_hash: commit)
    monkeypatch.setattr(signing.keys, "verify_signature", lambda found: (True, "ok"))
    monkeypatch.setattr(signing.keys, "load_public_key_hex", lambda root: None)
    seen = operations.run(area.VERIFY_COMMIT, contracts.VerifyCommit("h"), _context(repo))
    assert seen["signed_by"] == "importer" and seen["imported_from"] == "dvc" and not seen["signed_with_this_repos_key"]


def test_an_attestation_of_staged_work_adds_no_marker_file(repo, monkeypatch):
    (repo / "w.txt").write_text("1", encoding="utf-8")
    assert _av("add", "w.txt").exit_code == 0
    written = signing.invoke_mergeless_attest_tag(repo, ["attest:0"])
    assert written and not (repo / ".av" / "attestations.log").exists()


def test_a_file_without_a_hash_names_no_object():
    assert archive._collect_exportable_object_hashes([{"tree": {"a": {}, "b": {"hash": "x"}}}]) == {"x"}


def test_unsealing_writes_the_file_and_says_so(repo, monkeypatch):
    monkeypatch.setenv("AV_SECRETS_KEY", "a long random string for this test")
    (repo / ".env").write_text("API_TOKEN=abc\n", encoding="utf-8")
    assert _av("secrets", "seal", "--remove-plain").exit_code == 0
    done = _av("secrets", "unseal", "--out", "plain.env")
    assert done.exit_code == 0 and "owner-only" in done.output
    assert (repo / "plain.env").read_text(encoding="utf-8") == "API_TOKEN=abc\n"
    assert json.loads(_av("--output", "json", "secrets", "unseal", "--out", "again.env").output)["ok"]
