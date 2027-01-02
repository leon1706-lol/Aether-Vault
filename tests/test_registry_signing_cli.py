"""av registry keys/export-signature/verify/attest against real repos: unsigned, ed25519-signed, tampered and HMAC-attested."""
import json

import pytest
from click.testing import CliRunner

from python.av_cli.main import cli

pytest.importorskip("cryptography")


def av(*args):
    return CliRunner().invoke(cli, list(args))


def avj(*args):
    result = CliRunner().invoke(cli, ["--output", "json", *args])
    return result, (json.loads(result.output).get("data") if result.output.strip().startswith("{") else None)


@pytest.fixture
def isolated(repo, monkeypatch):
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setenv("AV_HOME", str(repo / "home"))
    import python.av_engine.client as client_module

    monkeypatch.setattr(client_module.VaultClient, "server_available", lambda self: False)
    return repo


def commit(repo, name, message="m"):
    (repo / name).write_text(name)
    assert av("add", name).exit_code == 0
    result, data = avj("commit", "-m", message, "--no-upload")
    assert result.exit_code in (0, 13), result.output
    return data["commit_hash"] if "commit_hash" in data else data["hash"]


def test_unsigned_commit_paths(isolated):
    assert "No signing keys" in av("registry", "keys", "list").output
    h = commit(isolated, "a.txt")
    unsigned = av("registry", "verify", h)
    assert unsigned.exit_code == 0 and "UNSIGNED" in unsigned.output
    result, data = avj("registry", "verify", h)
    assert data == {"verified": False, "reason": "unsigned", "scheme": None}
    assert av("registry", "export-signature", h).exit_code == 15
    assert av("registry", "verify", "0" * 64).exit_code == 15
    assert av("registry", "export-signature", "0" * 64).exit_code == 15
    assert av("registry", "attest", h).exit_code == 15


def test_signed_commit_roundtrip_export_and_tamper(isolated, tmp_path):
    assert av("registry", "keygen").exit_code == 0
    listed = av("registry", "keys", "list")
    assert listed.exit_code == 0 and "No signing keys" not in listed.output
    h = commit(isolated, "b.txt")
    ok = av("registry", "verify", h)
    assert ok.exit_code == 0 and "VERIFIED (this repo key)" in ok.output
    _, data = avj("registry", "verify", h)
    assert data["verified"] and data["scheme"] == "ed25519" and data["signed_with_this_repos_key"]

    blob_text = av("registry", "export-signature", h)
    assert blob_text.exit_code == 0 and '"fingerprint"' in blob_text.output
    _, blob = avj("registry", "export-signature", h)
    out = tmp_path / "sig.json"
    saved = av("registry", "export-signature", h, "--out", str(out))
    assert "Wrote signature record" in saved.output and json.loads(out.read_text())["fingerprint"] == blob["fingerprint"]
    saved_json, with_path = avj("registry", "export-signature", h, "--out", str(out))
    assert with_path["path"] == str(out)

    detached = av("registry", "verify", h, "--signature", str(out))
    assert detached.exit_code == 0 and "VERIFIED (detached record" in detached.output
    _, detached_json = avj("registry", "verify", h, "--signature", str(out))
    assert detached_json["verified"] and detached_json["scheme"] == "ed25519-detached"

    bad = json.loads(out.read_text())
    for key in ("signature", "sig"):
        if isinstance(bad.get(key), str):
            bad[key] = "00" * (len(bad[key]) // 2)
    forged = tmp_path / "forged.json"
    forged.write_text(json.dumps(bad))
    refused = av("registry", "verify", h, "--signature", str(forged))
    assert refused.exit_code == 15 and "TAMPERED OR INVALID" in refused.output
    _, refused_json = avj("registry", "verify", h, "--signature", str(forged))
    assert refused_json["verified"] is False

    commit_file = isolated / ".av" / "commits" / f"{h}.json"
    doc = json.loads(commit_file.read_text())
    doc["message"] = "edited after signing"
    commit_file.write_text(json.dumps(doc))
    tampered = av("registry", "verify", h)
    assert tampered.exit_code == 15 and "TAMPERED OR INVALID" in tampered.output
    _, tampered_json = avj("registry", "verify", h)
    assert tampered_json["verified"] is False


def test_hmac_attestation_flow(isolated):
    h = commit(isolated, "c.txt")
    cfg_path = isolated / ".av" / "config"
    cfg = json.loads(cfg_path.read_text())
    cfg["attest_key"] = "secret-key"
    cfg_path.write_text(json.dumps(cfg))
    attested = av("registry", "attest", h)
    assert attested.exit_code == 0 and "recorded via metadata commit" in attested.output
    result, data = avj("registry", "attest", h)
    assert data["commit"] == h and data["signature"]
    miss = av("registry", "verify", h)
    assert "NO MATCHING ATTESTATION" in miss.output
    _, scheme = avj("registry", "verify", h)
    assert scheme["scheme"] == "hmac-attest" and scheme["verified"] is False
    log = isolated / ".av" / "attestations.log"
    assert log.exists() and "tagged_at" in log.read_text()
