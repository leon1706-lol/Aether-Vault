"""database.py: audit chain backfill, RLS bypass hook, adoption helpers and the rolling-upgrade skip, on SQLite."""
import logging

import sqlalchemy as sa

from python.av_server import database
from python.av_server.audit_chain import compute_chain_hash

AUDIT = ("CREATE TABLE audit_log (id INTEGER PRIMARY KEY, ts TEXT, username TEXT, action TEXT, project_id TEXT,"
         " status_code INTEGER, details TEXT{extra})")


def engine_for(tmp_path):
    return sa.create_engine(f"sqlite:///{tmp_path / 'db.sqlite'}")


def test_audit_chain_backfill_covers_every_shape(tmp_path):
    engine = engine_for(tmp_path)
    with engine.begin() as conn:
        database._heal_audit_chain_hash(conn, set())
        conn.exec_driver_sql(AUDIT.format(extra=""))
        database._heal_audit_chain_hash(conn, {"audit_log"})
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE audit_log")
        conn.exec_driver_sql(AUDIT.format(extra=", chain_hash TEXT"))
        conn.exec_driver_sql("INSERT INTO audit_log (id, ts, username, action, project_id, status_code, details, chain_hash)"
                             " VALUES (1,'2026-01-01','a','x','p',200,'{}','done')")
        database._heal_audit_chain_hash(conn, {"audit_log"})
        assert conn.exec_driver_sql("SELECT chain_hash FROM audit_log").scalar() == "done"
        conn.exec_driver_sql("UPDATE audit_log SET chain_hash = NULL")
        conn.exec_driver_sql("INSERT INTO audit_log (id, ts, username, action, project_id, status_code, details)"
                             " VALUES (2,'2026-01-02','b','y','p',201,'{}')")
        database._heal_audit_chain_hash(conn, {"audit_log"})
        rows = conn.exec_driver_sql("SELECT chain_hash FROM audit_log ORDER BY id").fetchall()
    first = compute_chain_hash(None, "2026-01-01", "a", "x", "p", 200, "{}")
    assert rows[0][0] == first and rows[1][0] == compute_chain_hash(first, "2026-01-02", "b", "y", "p", 201, "{}")
    engine.dispose()


def test_rls_bypass_hook_fires_only_when_requested_with_or_without_tenancy(monkeypatch):
    executed = []

    class Connection:
        def execute(self, statement):
            executed.append(str(statement))

    class Session:
        def __init__(self, info):
            self.info = info

    monkeypatch.setattr(database, "TENANCY_ENFORCE", False)
    database._apply_bypass_rls(Session({}), None, Connection())
    assert executed == []
    database._apply_bypass_rls(Session({"bypass_rls": True}), None, Connection())
    assert "app.bypass_rls" in executed[0]

    class Sqlite(Connection):
        dialect = type("Dialect", (), {"name": "sqlite"})()

    database._apply_bypass_rls(Session({"bypass_rls": True}), None, Sqlite())
    assert len(executed) == 1


def test_unrecorded_chain_and_missing_table_creation(tmp_path):
    engine = engine_for(tmp_path)
    with engine.begin() as conn:
        assert database._unrecorded_chain(conn, set()) is True
        conn.exec_driver_sql("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
        assert database._unrecorded_chain(conn, {"alembic_version"}) is True
    engine.dispose()


def test_a_newer_schema_is_left_alone_with_a_warning(tmp_path, caplog):
    engine = engine_for(tmp_path)
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
        conn.exec_driver_sql("INSERT INTO alembic_version VALUES ('9999_future')")
        with caplog.at_level(logging.WARNING):
            database._ensure_schema_sync(conn, database._alembic_config())
    assert "newer binary already" in caplog.text
    engine.dispose()
