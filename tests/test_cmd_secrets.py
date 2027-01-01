"""`av secrets seal|unseal|status` and the doctor warning (T2)."""
import json

import pytest
from click.testing import CliRunner

from python.av_areas.governance.command.secrets import sensitive_keys
from python.av_cli.main import cli

ENV = "AV_API_TOKEN=tok-123\nPOSTGRES_PASSWORD=pw\nPUBLIC_URL=http://x\nEMPTY_TOKEN=\n# AV_SECRET_KEY=commented\n"


def av(*args):
    return CliRunner().invoke(cli, list(args))


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_SECRETS_KEY", "a long random test key")
    (tmp_path / ".env").write_bytes(ENV.encode())
    return tmp_path


def test_sensitive_keys_lists_only_non_empty_secret_looking_variables():
    assert sensitive_keys(ENV) == ["AV_API_TOKEN", "POSTGRES_PASSWORD"]
    assert sensitive_keys("export AV_AUTH_USERS={}\nNAME=x") == ["AV_AUTH_USERS"]


def test_seal_encrypts_and_unseal_round_trips(box):
    sealed = av("--output", "json", "secrets", "seal")
    assert sealed.exit_code == 0, sealed.output
    assert json.loads(sealed.output)["data"]["secrets"] == 2
    body = (box / ".env.sealed").read_text()
    assert body.startswith("AV-SEALED-1\n") and "tok-123" not in body
    out = av("--output", "json", "secrets", "unseal", "--out", str(box / "back.env"))
    assert out.exit_code == 0 and (box / "back.env").read_bytes() == ENV.encode()
    assert "tok-123" not in out.output
    assert av("secrets", "unseal", "--stdout").output.replace("\r\n", "\n") == ENV


def test_seal_can_remove_the_plaintext(box):
    result = av("secrets", "seal", "--remove-plain")
    assert result.exit_code == 0 and "plaintext removed" in result.output and not (box / ".env").exists()


def test_unseal_fails_closed(box, monkeypatch):
    av("secrets", "seal")
    monkeypatch.setenv("AV_SECRETS_KEY", "another key")
    wrong = av("secrets", "unseal", "--stdout")
    assert wrong.exit_code == 15 and "wrong key" in wrong.output
    monkeypatch.setenv("AV_SECRETS_KEY", "a long random test key")
    sealed = box / ".env.sealed"
    sealed.write_text(sealed.read_text().replace("g", "h", 3))
    assert av("secrets", "unseal", "--stdout").exit_code == 15
    sealed.write_text("not sealed\n")
    assert "not a sealed env file" in av("secrets", "unseal", "--stdout").output
    assert av("secrets", "unseal", "--in", "missing").exit_code == 15
    monkeypatch.delenv("AV_SECRETS_KEY")
    assert "AV_SECRETS_KEY" in av("secrets", "seal").output


def test_unseal_needs_a_destination_and_never_prints_secrets_in_json_mode(box):
    av("secrets", "seal")
    assert "--out PATH or --stdout" in av("secrets", "unseal").output
    refused = av("--output", "json", "secrets", "unseal", "--stdout")
    assert refused.exit_code == 15 and "tok-123" not in refused.output
    assert av("secrets", "seal", "--env-file", "nope").exit_code == 15


def test_status_flags_plaintext_and_clears_after_sealing(box):
    flagged = av("secrets", "status")
    assert flagged.exit_code == 15 and "AV_API_TOKEN" in flagged.output
    as_json = av("--output", "json", "secrets", "status")
    assert as_json.exit_code == 15
    av("secrets", "seal", "--remove-plain")
    clean = av("secrets", "status")
    assert clean.exit_code == 0 and "no plaintext secrets" in clean.output
    assert json.loads(av("--output", "json", "secrets", "status").output)["data"]["sealed_file"] == ".env.sealed"


def test_doctor_warns_about_a_plaintext_env(box, monkeypatch):
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    assert av("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    report = av("doctor").output
    assert "secret(s) in plaintext" in report and "AV_API_TOKEN" in report
    (box / ".env").unlink()
    assert "secret(s) in plaintext" not in av("doctor").output
