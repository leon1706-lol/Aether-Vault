"""`av admin backup` create / verify / restore with every external program faked."""
import json
import subprocess
import tarfile
from pathlib import Path

import pytest
from click.testing import CliRunner

from python.av_areas.governance.server.service import backup as backup_service
from python.av_cli.main import cli

URL = "postgresql+asyncpg://u:p@h/db"


class Fake:
    """Records subprocess calls; psql answers from a table, everything else succeeds."""

    def __init__(self, tmp, fail_on=None, table_count="0", restore_rc=0, restore_err=""):
        self.calls, self.tmp, self.fail_on = [], tmp, fail_on
        self.table_count, self.restore_rc, self.restore_err = table_count, restore_rc, restore_err

    def run(self, cmd, **kw):
        self.calls.append(cmd)
        joined = " ".join(map(str, cmd))
        if self.fail_on and self.fail_on in joined:
            raise subprocess.CalledProcessError(1, cmd)
        if cmd[:2] == ["docker", "cp"] and ":" not in str(cmd[-1])[2:]:
            Path(cmd[-1]).write_bytes(b"copied")
        if "psql" in joined:
            out = {"alembic_version": "0004", "SELECT id FROM tenants": "t1\nt2"}
            text = next((v for k, v in out.items() if k in joined), None)
            if text is None:
                text = "tenants:2,users:3" if "string_agg" in joined or "count" in joined and "information_schema" not in joined else self.table_count
            if "information_schema" in joined:
                text = self.table_count
            return subprocess.CompletedProcess(cmd, 0, stdout=text + "\n", stderr="")
        if "pg_restore" in joined:
            return subprocess.CompletedProcess(cmd, self.restore_rc, stdout="", stderr=self.restore_err)
        if kw.get("stdout") is not None and hasattr(kw["stdout"], "write"):
            kw["stdout"].write(b"dump-bytes")
        if "pg_dump" in joined and "-f" in cmd:
            pass
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")


@pytest.fixture
def fake(tmp_path, monkeypatch):
    f = Fake(tmp_path)
    monkeypatch.setattr(backup_service.subprocess, "run", f.run)
    monkeypatch.setattr(backup_service.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setenv("AV_AUDIT_SIGNING_KEY_PATH", str(_signing_key(tmp_path)))
    monkeypatch.delenv("AV_BACKUP_PASSPHRASE", raising=False)
    return f


def _signing_key(tmp_path):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    path = tmp_path / "backup-sign.pem"
    path.write_bytes(Ed25519PrivateKey.generate().private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return path


def run(*args, **kw):
    return CliRunner().invoke(cli, list(args), **kw)


def make_data(tmp_path):
    data = tmp_path / "data"
    (data / "ab").mkdir(parents=True)
    (data / "ab" / "cd").write_bytes(b"obj")
    return data


def test_create_local_pg_dump_writes_manifest(tmp_path, fake):
    out = tmp_path / "bk"
    result = run("--output", "json", "admin", "backup", "create", str(out), "--database-url", URL,
                 "--data-dir", str(make_data(tmp_path)))
    assert result.exit_code == 0, result.output
    manifest = json.loads(result.output)["data"]
    assert manifest["schema"] == "backup-manifest-1.0"
    assert (out / "objects.tar.gz").is_file() and (out / "manifest.json").is_file()


def test_create_text_output_and_containers(tmp_path, fake):
    out = tmp_path / "bk"
    result = run("admin", "backup", "create", str(out), "--database-url", URL, "--db-container", "pg",
                 "--engine-container", "eng")
    assert result.exit_code == 0, result.output
    assert "Backup written" in result.output and "alembic head" in result.output
    assert any("docker" in c[0] and "cp" in c for c in fake.calls)


def test_create_tolerates_failing_metadata_queries(tmp_path, monkeypatch, fake):
    fake.fail_on = "psql"
    result = run("--output", "json", "admin", "backup", "create", str(tmp_path / "bk"), "--database-url", URL,
                 "--data-dir", str(make_data(tmp_path)))
    assert result.exit_code == 0
    data = json.loads(result.output)["data"]
    assert data["alembic_head"] is None


def test_create_validation_failures(tmp_path, monkeypatch, fake):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("AV_DATA_DIR", raising=False)
    assert run("admin", "backup", "create", str(tmp_path / "a")).exit_code == 15
    assert run("admin", "backup", "create", str(tmp_path / "a"), "--database-url", URL).exit_code == 15
    missing = run("admin", "backup", "create", str(tmp_path / "a"), "--database-url", URL,
                  "--data-dir", str(tmp_path / "nope"))
    assert missing.exit_code == 15
    monkeypatch.setattr(backup_service.shutil, "which", lambda name: None)
    nodump = run("admin", "backup", "create", str(tmp_path / "a"), "--database-url", URL,
                 "--data-dir", str(make_data(tmp_path)))
    assert nodump.exit_code == 15


def _backup(tmp_path, fake):
    out = tmp_path / "bk"
    assert run("admin", "backup", "create", str(out), "--database-url", URL,
               "--data-dir", str(make_data(tmp_path))).exit_code == 0
    return out


def test_verify_ok_and_drift(tmp_path, fake):
    out = _backup(tmp_path, fake)
    good = run("--output", "json", "admin", "backup", "verify", str(out))
    assert good.exit_code == 0
    (out / "db.dump").write_bytes(b"tampered")
    (out / "objects.tar.gz").unlink()
    bad = run("--output", "json", "admin", "backup", "verify", str(out))
    problems = json.loads(bad.output)["data"]["problems"]
    assert any("sha256 mismatch" in p for p in problems) and any("missing" in p for p in problems)
    assert run("admin", "backup", "verify", str(out)).exit_code == 15


def test_verify_rejects_missing_or_foreign_manifest(tmp_path):
    empty = tmp_path / "e"
    empty.mkdir()
    assert run("admin", "backup", "verify", str(empty)).exit_code == 15
    (empty / "manifest.json").write_text('{"schema": "other"}')
    assert run("admin", "backup", "verify", str(empty)).exit_code == 15


def test_verify_flags_unknown_alembic_head(tmp_path, fake):
    out = _backup(tmp_path, fake)
    manifest = json.loads((out / "manifest.json").read_text())
    manifest["alembic_head"] = "not-a-revision"
    (out / "manifest.json").write_text(json.dumps(manifest))
    result = run("--output", "json", "admin", "backup", "verify", str(out))
    assert any("alembic_head" in p for p in json.loads(result.output)["data"]["problems"])


@pytest.fixture
def healed(monkeypatch):
    import av_server.database as database

    async def fake_apply(engine):
        return None

    class Engine:
        async def dispose(self):
            return None

    monkeypatch.setattr(database, "_apply_schema", fake_apply)
    monkeypatch.setattr(database, "create_async_engine", lambda *a, **k: Engine())


def test_restore_local_and_json(tmp_path, fake, healed):
    out = _backup(tmp_path, fake)
    target = tmp_path / "restored"
    result = run("--output", "json", "admin", "backup", "restore", str(out), "--database-url", URL,
                 "--data-dir", str(target))
    assert result.exit_code == 0, result.output
    assert (target / "ab" / "cd").read_bytes() == b"obj"
    text = run("admin", "backup", "restore", str(out), "--database-url", URL, "--data-dir", str(tmp_path / "r2"))
    assert "Restored from" in text.output


def test_restore_refuses_nonempty_database_without_force(tmp_path, fake, healed):
    out = _backup(tmp_path, fake)
    fake.table_count = "7"
    refused = run("admin", "backup", "restore", str(out), "--database-url", URL, "--data-dir", str(tmp_path / "r"))
    assert refused.exit_code == 15 and "7 table" in refused.output
    fake.fail_on = "psql"
    unreadable = run("admin", "backup", "restore", str(out), "--database-url", URL, "--data-dir", str(tmp_path / "r"))
    assert unreadable.exit_code == 0


def test_restore_via_containers(tmp_path, fake, healed):
    out = _backup(tmp_path, fake)
    result = run("admin", "backup", "restore", str(out), "--database-url", URL, "--db-container", "pg",
                 "--engine-container", "eng", "--force")
    assert result.exit_code == 0, result.output
    assert any("tar" in c for c in fake.calls)


def test_restore_pg_restore_outcomes(tmp_path, fake, healed):
    out = _backup(tmp_path, fake)
    args = ("admin", "backup", "restore", str(out), "--database-url", URL, "--data-dir", str(tmp_path / "r"), "--force")
    fake.restore_rc = 1
    fake.restore_err = 'ERROR: unrecognized configuration parameter "transaction_timeout"'
    assert run(*args).exit_code == 0
    fake.restore_err = "ERROR: something real"
    assert run(*args).exit_code == 15
    fake.restore_err = ""
    assert run(*args).exit_code == 15


def test_restore_validation_failures(tmp_path, monkeypatch, fake, healed):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("AV_DATA_DIR", raising=False)
    out = _backup(tmp_path, fake)
    assert run("admin", "backup", "restore", str(out)).exit_code == 15
    assert run("admin", "backup", "restore", str(out), "--database-url", URL).exit_code == 15
    empty = tmp_path / "empty"
    empty.mkdir()
    assert run("admin", "backup", "restore", str(empty), "--database-url", URL, "--data-dir", str(tmp_path / "r")).exit_code == 15
    monkeypatch.setattr(backup_service.shutil, "which", lambda name: None)
    assert run("admin", "backup", "restore", str(out), "--database-url", URL, "--data-dir", str(tmp_path / "r"),
               "--force").exit_code == 15


def test_restore_without_data_filter_rejects_traversal(tmp_path, monkeypatch, fake, healed):
    out = _backup(tmp_path, fake)
    class NoFilter:
        def __getattr__(self, name):
            if name == "data_filter":
                raise AttributeError(name)
            return getattr(tarfile, name)

    monkeypatch.setattr(backup_service, "tarfile", NoFilter())
    target = tmp_path / "plain"
    ok = run("admin", "backup", "restore", str(out), "--database-url", URL, "--data-dir", str(target), "--force")
    assert ok.exit_code == 0, ok.output
    evil = out / "objects.tar.gz"
    with tarfile.open(evil, "w:gz") as tf:
        payload = tmp_path / "p"
        payload.write_bytes(b"x")
        tf.add(payload, arcname="../escape")
    manifest = json.loads((out / "manifest.json").read_text())
    manifest["objects"]["sha256"] = backup_service.sha256_file(evil)
    (out / "manifest.json").write_text(json.dumps(manifest))
    bad = run("admin", "backup", "restore", str(out), "--database-url", URL, "--data-dir", str(tmp_path / "t2"), "--force",
              "--allow-unsigned")
    assert bad.exception is not None and "path traversal" in str(bad.exception)


def test_av_version_falls_back(monkeypatch):
    import python.av_cli._version as v

    monkeypatch.delattr(v, "__version__", raising=False)
    assert backup_service._av_version() == "dev"
    assert backup_service._now_iso().endswith("Z")
