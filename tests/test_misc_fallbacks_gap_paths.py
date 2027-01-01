"""Fail-soft fallbacks: missing crypto libraries, unreadable registries, session principals, optional torch/pip introspection."""
import asyncio
import sys
import types

import pytest

from python.av_areas.runs.service import env as cmd_env
from python.av_cli import core
from python.av_server import audit_signing, identity, sso_crypto


def test_crypto_probes_return_none_without_the_library(monkeypatch):
    monkeypatch.setitem(sys.modules, "cryptography", None)
    monkeypatch.setitem(sys.modules, "cryptography.fernet", None)
    monkeypatch.setitem(sys.modules, "cryptography.hazmat.primitives.asymmetric.ed25519", None)
    assert audit_signing._crypto() is None and sso_crypto._fernet() is None


def test_public_key_is_unknown_without_a_private_key_or_pub_file(tmp_path, monkeypatch):
    pytest.importorskip("cryptography")
    monkeypatch.setenv("AV_AUDIT_SIGNING_KEY_PATH", str(tmp_path / "none.pem"))
    assert audit_signing.public_key_hex() is None


def test_corrupt_local_registry_reads_as_empty(tmp_path):
    (tmp_path / ".av").mkdir()
    (tmp_path / ".av" / "registry.json").write_text("{broken")
    assert core.load_registry(tmp_path) == {"tags": [], "metrics": []}


def test_environment_snapshots_survive_broken_introspection(monkeypatch):
    torch = types.ModuleType("torch")
    torch.initial_seed = lambda: (_ for _ in ()).throw(RuntimeError("no seed"))
    monkeypatch.setitem(sys.modules, "torch", torch)
    import importlib.metadata as metadata

    monkeypatch.setattr(metadata, "distributions", lambda: (_ for _ in ()).throw(RuntimeError("no metadata")))
    snap = cmd_env._collect(full=True)
    assert "torch_initial_seed" not in snap.get("seeds", {}) and "freeze" not in snap


def test_session_tokens_resolve_to_a_principal(monkeypatch):
    row = types.SimpleNamespace(revoked_at=None, expires_at=identity._utcnow_naive().replace(year=2999), user_id="u", tenant_id="t",
                                account_id=None)

    class Result:
        def __init__(self, value):
            self.value = value

        def scalar_one_or_none(self):
            return self.value

    class Db:
        def __init__(self):
            self.answers = [Result(row), Result("alice")]

        async def execute(self, stmt):
            return self.answers.pop(0)

    async def permissions(db, tenant_id, subject_type, subject_id):
        return [], ["viewer"], {}

    monkeypatch.setattr(identity, "_permissions_for_subject", permissions)
    identity._principal_cache.clear()
    principal = asyncio.run(identity.resolve_session(Db(), "raw-session-token"))
    assert principal.username == "alice" and principal.scopes == ["read"] and principal.auth_method == "session"
    identity._principal_cache.clear()


def test_backup_verification_tolerates_an_unreadable_migration_chain(tmp_path, monkeypatch):
    import hashlib
    import json

    from click.testing import CliRunner

    from python.av_cli.main import cli
    import av_server.database as database

    monkeypatch.setattr(database, "_alembic_config", lambda: (_ for _ in ()).throw(RuntimeError("no alembic")))
    (tmp_path / "d").write_bytes(b"d")
    (tmp_path / "o").write_bytes(b"o")
    manifest = {"schema": "backup-manifest-1.0", "alembic_head": "x",
                "database": {"file": "d", "sha256": hashlib.sha256(b"d").hexdigest(), "bytes": 1},
                "objects": {"file": "o", "sha256": hashlib.sha256(b"o").hexdigest(), "bytes": 1}}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    assert "Backup verified" in CliRunner().invoke(cli, ["admin", "backup", "verify", str(tmp_path)]).output
