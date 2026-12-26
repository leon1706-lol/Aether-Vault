"""Migrations 0020-0023 against a real Postgres: a filled v1.10 schema upgrades and downgrades, and the app role
cannot read a platform table."""
import asyncio
import os
import uuid
from urllib.parse import urlsplit

import pytest
from alembic import command

from av_server.database import _alembic_config
from av_server.models import PLATFORM_TABLES, WORKSPACE_TABLES

ADMIN_URL = os.environ.get("AV_TEST_DATABASE_URL", "postgresql+asyncpg://av_user:av_password@localhost:5432/aether_vault_test")


def _plain(url):
    return url.replace("postgresql+asyncpg://", "postgresql://")


async def _query(url, *statements):
    import asyncpg

    conn = await asyncpg.connect(_plain(url), timeout=5)
    try:
        rows = []
        for statement in statements:
            rows = await conn.fetch(statement)
        return rows
    finally:
        await conn.close()


def query(url, *statements):
    return asyncio.run(_query(url, *statements))


@pytest.fixture
def scratch_database():
    name = f"av_mig_{uuid.uuid4().hex[:10]}"
    try:
        query(ADMIN_URL, f"CREATE DATABASE {name}")
    except Exception as exc:
        pytest.skip(f"Postgres not reachable or cannot create databases: {type(exc).__name__}")
    url = urlsplit(ADMIN_URL)._replace(path=f"/{name}").geturl()
    try:
        yield url
    finally:
        query(ADMIN_URL, f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


def migrate(url, direction, revision):
    cfg = _alembic_config()
    cfg.set_main_option("sqlalchemy.url", url)
    getattr(command, direction)(cfg, revision)


def tables(url):
    return {r["tablename"] for r in query(url, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}


def test_a_filled_v110_schema_upgrades_downgrades_and_upgrades_again(scratch_database):
    url, new = scratch_database, set(PLATFORM_TABLES) | set(WORKSPACE_TABLES)
    migrate(url, "upgrade", "0019")
    tenant = "00000000-0000-0000-0000-000000000001"
    query(url, f"INSERT INTO users (id, tenant_id, username, status, source) VALUES ('u1', '{tenant}', 'kim', 'active', 'local')",
          f"INSERT INTO projects (id, tenant_id, name) VALUES ('p1', '{tenant}', 'p1')")
    assert not new & tables(url)
    migrate(url, "upgrade", "head")
    assert new <= tables(url)
    assert query(url, "SELECT username, account_id FROM users")[0]["username"] == "kim"
    migrate(url, "downgrade", "0019")
    assert not new & tables(url)
    assert query(url, "SELECT count(*) AS n FROM projects")[0]["n"] == 1
    migrate(url, "upgrade", "head")
    assert new <= tables(url)


def test_the_models_match_the_migrated_schema(scratch_database):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from sqlalchemy.ext.asyncio import create_async_engine

    from av_server.models import Base

    migrate(scratch_database, "upgrade", "head")
    new = set(PLATFORM_TABLES) | set(WORKSPACE_TABLES)

    async def differences():
        engine = create_async_engine(scratch_database)
        try:
            async with engine.connect() as conn:
                return await conn.run_sync(lambda c: compare_metadata(MigrationContext.configure(c), Base.metadata))
        finally:
            await engine.dispose()

    def table_of(diff):
        item = diff[0] if isinstance(diff, list) else diff
        if isinstance(diff, list):
            return item[2]
        target = item[1]
        return getattr(target, "name", None) if not hasattr(target, "table") else target.table.name

    assert [d for d in asyncio.run(differences()) if table_of(d) in new] == []


def test_the_app_role_sees_no_platform_table_without_the_bypass(scratch_database):
    url = scratch_database
    migrate(url, "upgrade", "head")
    query(url, "INSERT INTO accounts (id, email) VALUES ('a1', 'x@example.org')")
    app = urlsplit(url)
    app_url = app._replace(netloc=f"av_app:av_app_password@{app.hostname}:{app.port}").geturl()
    assert query(app_url, "SELECT count(*) AS n FROM accounts")[0]["n"] == 0
    assert query(app_url, "SELECT set_config('app.bypass_rls', 'true', false)", "SELECT count(*) AS n FROM accounts")[0]["n"] == 1
    for table in PLATFORM_TABLES:
        flags = query(url, f"SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = '{table}'")[0]
        assert flags["relrowsecurity"] and flags["relforcerowsecurity"], table
    with pytest.raises(Exception, match="row-level security"):
        query(app_url, "INSERT INTO accounts (id, email) VALUES ('a2', 'y@example.org')")


def test_the_app_role_sees_only_its_own_tenants_workload_rows(scratch_database):
    url = scratch_database
    migrate(url, "upgrade", "head")
    for tenant in ("one", "two"):
        query(url, f"INSERT INTO tenants (id, name, slug) VALUES ('{tenant}', '{tenant}', '{tenant}')")
        query(url, f"INSERT INTO workload_issuers (id, tenant_id, name, issuer, audience, created_by) "
                   f"VALUES ('{tenant}', '{tenant}', 'prod', 'https://{tenant}', 'av', 'test')")
    parts = urlsplit(url)
    app_url = parts._replace(netloc=f"av_app:av_app_password@{parts.hostname}:{parts.port}").geturl()
    count = "SELECT id FROM workload_issuers"
    assert query(app_url, count) == []
    seen = query(app_url, "SELECT set_config('app.tenant_id', 'one', false)", count)
    assert [row["id"] for row in seen] == ["one"]
    with pytest.raises(Exception, match="row-level security"):
        query(app_url, "SELECT set_config('app.tenant_id', 'one', false)",
              "INSERT INTO workload_issuers (id, tenant_id, name, issuer, audience, created_by) VALUES ('x', 'two', 'n', 'https://x', 'av', 't')")
