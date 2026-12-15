"""Backup encryption (T16) and signed manifests (T13)."""
import json

import pytest
from test_admin_backup_commands import URL, _signing_key, fake, healed, make_data, run  # noqa: F401

from python.av_cli import backup_security as bsec


def _create(tmp_path, *extra):
    out = tmp_path / "bk"
    result = run("--output", "json", "admin", "backup", "create", str(out), "--database-url", URL,
                 "--data-dir", str(tmp_path / "data" if (tmp_path / "data").exists() else make_data(tmp_path)), *extra)
    assert result.exit_code == 0, result.output
    return out, json.loads(result.output)["data"]


def _restore(out, tmp_path, *extra):
    return run("--output", "json", "admin", "backup", "restore", str(out), "--database-url", URL,
               "--data-dir", str(tmp_path / "restored"), "--force", *extra)


def test_file_encryption_round_trips_across_chunks_and_rejects_wrong_or_altered_input(tmp_path, monkeypatch):
    monkeypatch.setattr(bsec, "CHUNK", 16)
    plain = tmp_path / "p"
    plain.write_bytes(bytes(range(256)) * 3)
    sealed, back = tmp_path / "p.enc", tmp_path / "p.out"
    bsec.encrypt_file(plain, sealed, "pw")
    bsec.decrypt_file(sealed, back, "pw")
    assert back.read_bytes() == plain.read_bytes() and plain.read_bytes() not in sealed.read_bytes()
    with pytest.raises(bsec.BackupSecurityError, match="did not authenticate"):
        bsec.decrypt_file(sealed, back, "wrong")
    raw = sealed.read_bytes()
    flipped = bytearray(raw)
    flipped[40] ^= 1
    (tmp_path / "flip").write_bytes(bytes(flipped))
    with pytest.raises(bsec.BackupSecurityError):
        bsec.decrypt_file(tmp_path / "flip", back, "pw")
    # dropping the last chunk must not look like a shorter valid file
    first = len(bsec.MAGIC) + 16 + 4 + (16 + 16)
    (tmp_path / "cut").write_bytes(raw[:first])
    with pytest.raises(bsec.BackupSecurityError):
        bsec.decrypt_file(tmp_path / "cut", back, "pw")
    (tmp_path / "cut2").write_bytes(raw[:first + 2])
    with pytest.raises(bsec.BackupSecurityError, match="truncated"):
        bsec.decrypt_file(tmp_path / "cut2", back, "pw")
    (tmp_path / "plainfile").write_bytes(b"not encrypted at all, long enough")
    with pytest.raises(bsec.BackupSecurityError, match="not an encrypted"):
        bsec.decrypt_file(tmp_path / "plainfile", back, "pw")


def test_an_encrypted_backup_holds_no_plaintext_and_restores_with_the_passphrase(tmp_path, fake, healed, monkeypatch):  # noqa: F811
    monkeypatch.setenv("AV_BACKUP_PASSPHRASE", "correct horse")
    out, manifest = _create(tmp_path)
    assert manifest["encryption"]["alg"].startswith("scrypt") and manifest["signed"] is True
    assert (out / "db.dump.enc").is_file() and not (out / "db.dump").exists() and not (out / "objects.tar.gz").exists()
    assert b"dump-bytes" not in (out / "db.dump.enc").read_bytes()
    verified = json.loads(run("--output", "json", "admin", "backup", "verify", str(out)).output)["data"]
    assert verified["encrypted"] is True and verified["signature"] == "valid" and verified["ok"] is True
    ok = _restore(out, tmp_path)
    assert ok.exit_code == 0, ok.output
    assert (tmp_path / "restored" / "ab" / "cd").read_bytes() == b"obj"
    monkeypatch.setenv("AV_BACKUP_PASSPHRASE", "wrong")
    bad = _restore(out, tmp_path)
    assert bad.exit_code == 15 and "did not authenticate" in bad.output
    monkeypatch.delenv("AV_BACKUP_PASSPHRASE")
    assert _restore(out, tmp_path).exit_code == 15


def test_encrypt_without_a_passphrase_is_refused_and_no_encrypt_wins(tmp_path, fake, monkeypatch):  # noqa: F811
    monkeypatch.delenv("AV_BACKUP_PASSPHRASE", raising=False)
    refused = run("admin", "backup", "create", str(tmp_path / "a"), "--database-url", URL,
                  "--data-dir", str(make_data(tmp_path)), "--encrypt")  # creates tmp_path/data
    assert refused.exit_code == 15 and "AV_BACKUP_PASSPHRASE" in refused.output
    monkeypatch.setenv("AV_BACKUP_PASSPHRASE", "pw")
    out, manifest = _create(tmp_path, "--no-encrypt")
    assert manifest["encryption"] is None and (out / "db.dump").is_file()


def test_restore_refuses_unsigned_tampered_and_untrusted_manifests(tmp_path, fake, healed, monkeypatch):  # noqa: F811
    out, _ = _create(tmp_path)
    assert _restore(out, tmp_path).exit_code == 0
    public = json.loads((out / "manifest.sig").read_text())["public_key"]
    assert _restore(out, tmp_path, "--trusted-key", public).exit_code == 0
    other = _restore(out, tmp_path, "--trusted-key", "00" * 32)
    assert other.exit_code == 15 and "other than the trusted" in other.output
    manifest = json.loads((out / "manifest.json").read_text())
    manifest["tenant_ids"] = ["attacker"]
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True))
    forged = _restore(out, tmp_path)
    assert forged.exit_code == 15 and "does not match" in forged.output
    assert _restore(out, tmp_path, "--allow-unsigned").exit_code == 0
    assert json.loads(run("--output", "json", "admin", "backup", "verify", str(out)).output)["data"]["signature"] == "invalid"
    (out / "manifest.sig").unlink()
    missing = _restore(out, tmp_path)
    assert missing.exit_code == 15 and "no manifest.sig" in missing.output


def test_restore_refuses_a_swapped_archive_even_when_unsigned_is_allowed(tmp_path, fake, healed):  # noqa: F811
    out, _ = _create(tmp_path)
    (out / "objects.tar.gz").write_bytes(b"swapped")
    result = _restore(out, tmp_path, "--allow-unsigned")
    assert result.exit_code == 15 and "checksum" in result.output


def test_without_a_signing_key_the_backup_is_unsigned(tmp_path, fake, monkeypatch):  # noqa: F811
    monkeypatch.delenv("AV_AUDIT_SIGNING_KEY_PATH")
    out, manifest = _create(tmp_path)
    assert manifest["signed"] is False and not (out / "manifest.sig").exists()
    assert json.loads(run("--output", "json", "admin", "backup", "verify", str(out)).output)["data"]["signature"] == "unsigned"
    explicit = _signing_key(tmp_path)
    again, signed = _create(tmp_path, "--sign-key", str(explicit))
    assert signed["signed"] is True and again == out
