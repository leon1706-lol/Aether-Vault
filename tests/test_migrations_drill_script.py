"""scripts/migrations_drill.py with fake asyncpg and alembic."""
import importlib.util
import sys
import types
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "migrations_drill.py"
spec = importlib.util.spec_from_file_location("cov_migrations_drill", SCRIPT)
drill = importlib.util.module_from_spec(spec)
sys.modules["cov_migrations_drill"] = drill
spec.loader.exec_module(drill)


class FakeConn:
    def __init__(self, exists=True, version="002"):
        self.exists, self.version, self.closed = exists, version, False

    async def fetchval(self, sql):
        return self.exists if "EXISTS" in sql else self.version

    async def close(self):
        self.closed = True


def test_dsn_and_current_revision(monkeypatch):
    assert drill._asyncpg_dsn("postgresql+asyncpg://u@h/db") == "postgresql://u@h/db"
    conns = []

    async def connect(dsn):
        assert dsn == "postgresql://u@h/db"
        conns.append(FakeConn(**state))
        return conns[-1]

    monkeypatch.setitem(sys.modules, "asyncpg", types.SimpleNamespace(connect=connect))
    import asyncio

    state = {"exists": True, "version": "002"}
    assert asyncio.run(drill._current_db_revision("postgresql+asyncpg://u@h/db")) == "002"
    state = {"exists": False}
    assert asyncio.run(drill._current_db_revision("postgresql+asyncpg://u@h/db")) is None
    assert all(c.closed for c in conns)


def test_ordered_revisions_sorts_lexicographically():
    script = types.SimpleNamespace(walk_revisions=lambda: [types.SimpleNamespace(revision=r) for r in ("003", "001", "002")])
    assert drill._ordered_revisions(script) == ["001", "002", "003"]


def test_main_requires_database_url(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert drill.main() == 1
    assert "DATABASE_URL must point" in capsys.readouterr().err


class World:
    """Fake alembic + database tracking one linear chain."""

    def __init__(self, chain, drift_at=None):
        self.chain, self.pos, self.drift_at = chain, -1, drift_at
        self.log = []

    def upgrade(self, cfg, target):
        self.pos = len(self.chain) - 1 if target == "head" else self.pos + 1
        if self.drift_at == ("up", self.pos):
            self.pos, self.drift_at = self.pos - 1, None

    def downgrade(self, cfg, target):
        self.pos -= 1
        if self.drift_at == ("down", self.pos):
            self.pos, self.drift_at = self.pos + 1, None

    def current(self):
        return self.chain[min(self.pos, len(self.chain) - 1)] if self.pos >= 0 else None


def install(monkeypatch, world):
    chain = world.chain
    revs = {r: types.SimpleNamespace(revision=r, down_revision=chain[i - 1] if i else None) for i, r in enumerate(chain)}
    script = types.SimpleNamespace(walk_revisions=lambda: list(revs.values()), get_current_head=lambda: chain[-1],
                                   get_revision=lambda r: revs[r])
    alembic = types.ModuleType("alembic")
    alembic.command = types.SimpleNamespace(upgrade=world.upgrade, downgrade=world.downgrade)
    script_mod = types.ModuleType("alembic.script")
    script_mod.ScriptDirectory = types.SimpleNamespace(from_config=lambda cfg: script)
    database = types.ModuleType("av_server.database")
    database._alembic_config = lambda: object()
    monkeypatch.setitem(sys.modules, "alembic", alembic)
    monkeypatch.setitem(sys.modules, "alembic.script", script_mod)
    monkeypatch.setitem(sys.modules, "av_server.database", database)
    monkeypatch.setitem(sys.modules, "alembic.command", alembic.command)
    alembic.command = alembic.command

    async def current(url):
        return world.current()

    monkeypatch.setattr(drill, "_current_db_revision", current)
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://x/y")


def test_drill_passes_on_a_clean_chain(monkeypatch, capsys):
    install(monkeypatch, World(["001", "002", "003"]))
    assert drill.main() == 0
    out = capsys.readouterr().out
    assert "PASSED" in out and "chain: 3 revisions, head=003" in out


@pytest.mark.parametrize("drift", [("down", 0), ("up", 1)])
def test_drill_names_the_failing_step(monkeypatch, capsys, drift):
    install(monkeypatch, World(["001", "002", "003"], drift_at=drift))
    assert drill.main() == 1
    err = capsys.readouterr().err
    assert "FAILED" in err and "did not land where expected" in err
