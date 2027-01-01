"""Alembic adoption tests (v1.1.x hardening).

Always-run parts validate the migration chain statically and exercise the legacy-heal
logic on SQLite (the heal DDL is deliberately dialect-portable). Live-path assertions —
schema actually brought to head against Postgres, and a legacy volume healed + stamped —
live in tests/test_server.py behind the existing reachability skip.
"""

import ast
from pathlib import Path

import sqlalchemy as sa

from python.av_server.database import (
    MIGRATIONS_DIR,
    _LEGACY_COLUMNS,
    _alembic_config,
    _heal_legacy_columns,
    _heal_legacy_indexes,
    _schema_is_ahead_of_this_binary,
)

_MIGRATIONS = Path(MIGRATIONS_DIR)
_VERSIONS = _MIGRATIONS / "versions"


def test_migration_chain_resolves_to_single_head():
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(_alembic_config())
    heads = script.get_heads()
    assert heads == ["0030"], f"unexpected heads: {heads}"
    # walk_revisions() yields every revision reachable from head exactly once -- no
    # dangling down_revisions, no surprise second branch. The chain is strictly linear.
    walked = sorted(rev.revision for rev in script.walk_revisions())
    assert walked == ["0001", "0002", "0003", "0004", "0005", "0006", "0007", "0008",
                      "0009", "0010", "0011", "0012", "0013", "0014", "0015", "0016", "0017", "0018", "0019",
                      "0020", "0021", "0022", "0023", "0024", "0025", "0026", "0027", "0028", "0029", "0030"]


def test_env_py_is_valid_python():
    source = (_MIGRATIONS / "env.py").read_text(encoding="utf-8")
    ast.parse(source)  # raises on syntax errors
    # ast.parse alone accepts constructs that fail at compile stage, e.g. 'async
    # with'/'await' inside a plain def -- compile() enforces those semantics too.
    compile(source, str(_MIGRATIONS / "env.py"), "exec")
    # The programmatic-startup contract: env.py must honor an injected connection.
    assert 'attributes.get("connection")' in source


def test_baseline_covers_full_current_schema():
    source = (_VERSIONS / "0001_baseline.py").read_text(encoding="utf-8")
    for table in ("objects", "trees", "commits", "refs"):
        assert f'"{table}"' in source, f"baseline missing table {table}"
    for col in ("extra_parents", "chunks", "project_id", "root_tree_hash"):
        assert f'"{col}"' in source, f"baseline missing column {col}"
    # The two deliberate no-FK decisions must be documented where future editors look.
    assert "No FK" in source


def test_legacy_columns_map_matches_models():
    """Every entry in _LEGACY_COLUMNS must correspond to a real the models package column."""
    import io
    import re

    folder = Path(__file__).resolve().parents[1] / "python" / "av_server" / "models"
    paths = sorted(folder.glob("*.py")) + sorted(folder.parents[1].glob("av_areas/*/server/tables.py"))
    models_src = "".join(io.open(path, encoding="utf-8").read() + "\n" for path in paths)
    model_class = {
        "commits": "DBCommit", "trees": "DBTree", "audit_log": "DBAuditLog",
        "webhooks": "DBWebhook", "runs": "DBRun",
        "objects": "DBObject",  # v1.3.2 (migration 0014): tenant_id legacy-heal entry
        # v1.3.2 (migrations 0012/0013): every tenant-scoped table needs an entry here
        # too, once it gained a `tenant_id` legacy-heal DDL entry above.
        "refs": "DBRef", "run_commits": "DBRunCommit", "events": "DBEvent",
        "webhook_deliveries": "DBWebhookDelivery",
        "improver_versions": "DBImproverVersion", "change_sets": "DBChangeSet",
        "policy_packs": "DBPolicyPack", "canary_results": "DBCanaryResult",
        "project_freeze": "DBProjectFreeze", "eval_suites": "DBEvalSuite",
        "eval_results": "DBEvalResult", "eval_adapters": "DBEvalAdapter",
        "tasks": "DBTask", "plans": "DBPlan", "budgets": "DBBudget",
        "causal_links": "DBCausalLink", "strategy_entries": "DBStrategyEntry",
        "lessons": "DBLessons", "reviews": "DBReview", "critiques": "DBCritique",
        "blackboard_entries": "DBBlackboardEntry", "sandbox_jobs": "DBSandboxJob",
        "tool_manifests": "DBToolManifest", "action_logs": "DBActionLog",
        "users": "DBUser", "sessions": "DBSession", "projects": "DBProject",
    }
    # If this ever assert-fails, the model class for a NEW `_LEGACY_COLUMNS` table entry
    # is missing from the map above — add it, don't skip the check.
    assert set(_LEGACY_COLUMNS) <= set(model_class), (
        f"_LEGACY_COLUMNS references tables with no model_class entry: "
        f"{set(_LEGACY_COLUMNS) - set(model_class)}"
    )
    for table, cols in _LEGACY_COLUMNS.items():
        block = re.search(
            rf"class {model_class[table]}\(Base\):(.*?)(?=\nclass |\Z)",
            models_src,
            re.S,
        )
        assert block, f"the models package lost its {model_class[table]} class?"
        for col in cols:
            assert re.search(rf"^\s*{col} = Column\(", block.group(1), re.M), \
                f"_LEGACY_COLUMNS references {table}.{col}, which is not in the models package"


def test_heal_legacy_columns_adds_only_missing_on_sqlite(tmp_path):
    """The heal DDL is dialect-portable (TEXT/JSON), so SQLite proves the logic:
    missing columns added, present columns untouched, unrelated tables ignored."""
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE commits ("
            " hash VARCHAR PRIMARY KEY, message VARCHAR NOT NULL,"
            " author VARCHAR, parent_hash VARCHAR, root_tree_hash VARCHAR NOT NULL)"
        )
        conn.exec_driver_sql("CREATE TABLE trees (tree_hash VARCHAR, path_name VARCHAR)")
        # A table genuinely absent from _LEGACY_COLUMNS entirely (v1.3.2: "objects" no
        # longer qualifies for this role -- migration 0014 gave it a real tenant_id
        # heal entry too, so using it here would test the wrong thing).
        conn.exec_driver_sql("CREATE TABLE widgets (id VARCHAR PRIMARY KEY)")

    with engine.connect() as conn:
        before_commits = {c["name"] for c in sa.inspect(conn).get_columns("commits")}
        assert "extra_parents" not in before_commits

        _heal_legacy_columns(conn, {"commits", "trees", "widgets"})

        after_commits = {c["name"] for c in sa.inspect(conn).get_columns("commits")}
        after_trees = {c["name"] for c in sa.inspect(conn).get_columns("trees")}
        after_widgets = {c["name"] for c in sa.inspect(conn).get_columns("widgets")}
    engine.dispose()

    assert "extra_parents" in after_commits
    assert "chunks" in after_trees
    assert after_widgets == {"id"}  # untouched -- not in _LEGACY_COLUMNS at all


def test_heal_is_idempotent(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE commits (hash VARCHAR PRIMARY KEY, message VARCHAR NOT NULL)"
        )
    with engine.connect() as conn:
        _heal_legacy_columns(conn, {"commits"})
        # Second pass over the same database must not raise (column already there).
        _heal_legacy_columns(conn, {"commits"})
        cols = {c["name"] for c in sa.inspect(conn).get_columns("commits")}
    engine.dispose()
    assert "extra_parents" in cols


# v1.3.4 (todo.md item 39, W3g): the rolling-upgrade compatibility check —
# `_ensure_schema_sync` skips `alembic upgrade head` entirely (instead of crashing)
# when the database's recorded current revision isn't one this binary's own
# ScriptDirectory recognizes. `_schema_is_ahead_of_this_binary` is the pure detection
# logic; SQLite proves it identically to the heal-logic tests above (it only ever reads
# `alembic_version` + walks the REAL script directory, no dialect-specific DDL involved).
def test_schema_is_ahead_returns_false_when_no_version_table(tmp_path):
    from alembic.script import ScriptDirectory

    engine = sa.create_engine(f"sqlite:///{tmp_path / 'fresh.db'}")
    script = ScriptDirectory.from_config(_alembic_config())
    with engine.connect() as conn:
        assert _schema_is_ahead_of_this_binary(conn, script) is False
    engine.dispose()


def test_schema_is_ahead_returns_false_for_a_real_known_revision(tmp_path):
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    engine = sa.create_engine(f"sqlite:///{tmp_path / 'current.db'}")
    script = ScriptDirectory.from_config(_alembic_config())
    known_revision = sorted(rev.revision for rev in script.walk_revisions())[0]
    with engine.begin() as conn:
        MigrationContext.configure(conn).stamp(script, known_revision)
    with engine.connect() as conn:
        assert _schema_is_ahead_of_this_binary(conn, script) is False
    engine.dispose()


def test_schema_is_ahead_returns_true_for_an_unknown_future_revision(tmp_path):
    from alembic.script import ScriptDirectory

    engine = sa.create_engine(f"sqlite:///{tmp_path / 'future.db'}")
    script = ScriptDirectory.from_config(_alembic_config())
    with engine.begin() as conn:
        # A real alembic_version row this binary's chain has never heard of -- the state
        # a rolling upgrade leaves an older replica facing.
        conn.exec_driver_sql(
            "CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL, "
            "PRIMARY KEY (version_num))"
        )
        conn.exec_driver_sql("INSERT INTO alembic_version VALUES ('9999_from_the_future')")
    with engine.connect() as conn:
        assert _schema_is_ahead_of_this_binary(conn, script) is True
    engine.dispose()


def test_heal_legacy_indexes_creates_only_whats_missing_on_sqlite(tmp_path):
    """The index-shaped sibling of the column-heal test above — an adopted legacy
    volume's audit_log table must come out of healing with both missing indexes, without
    touching an unrelated column-level index (ix_audit_ts)."""
    from python.av_server.models import Base

    engine = sa.create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    with engine.begin() as conn:
        # Same shape Base.metadata declares for audit_log, minus the two indexes this
        # heal function adds -- tenant_id included since _heal_legacy_columns always
        # runs first in the real sequence this isolated test simulates a step of.
        conn.exec_driver_sql(
            "CREATE TABLE audit_log (id INTEGER PRIMARY KEY, ts DATETIME NOT NULL,"
            " username VARCHAR, action VARCHAR NOT NULL, project_id VARCHAR,"
            " details JSON, status_code INTEGER, tenant_id VARCHAR)"
        )
        conn.exec_driver_sql("CREATE INDEX ix_audit_ts ON audit_log (ts)")

    with engine.connect() as conn:
        before = {ix["name"] for ix in sa.inspect(conn).get_indexes("audit_log")}
        assert before == {"ix_audit_ts"}

        _heal_legacy_indexes(conn, {"audit_log"})

        after = {ix["name"] for ix in sa.inspect(conn).get_indexes("audit_log")}
    engine.dispose()

    # Confirms this is genuinely sourced from Base.metadata, not a hardcoded name list
    # that could drift from what DBAuditLog actually declares.
    declared = {ix.name for ix in Base.metadata.tables["audit_log"].indexes}
    assert {"ix_audit_log_username", "ix_audit_log_action"} <= after
    assert after == declared


def test_heal_legacy_indexes_is_idempotent(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    with engine.begin() as conn:
        # tenant_id included -- see the sibling test above for why (_heal_legacy_columns
        # always runs first in the real sequence this isolated test simulates a step of).
        conn.exec_driver_sql(
            "CREATE TABLE audit_log (id INTEGER PRIMARY KEY, ts DATETIME NOT NULL,"
            " username VARCHAR, action VARCHAR NOT NULL, project_id VARCHAR,"
            " details JSON, status_code INTEGER, tenant_id VARCHAR)"
        )
    with engine.connect() as conn:
        _heal_legacy_indexes(conn, {"audit_log"})
        # Second pass over the same database must not raise (indexes already there).
        _heal_legacy_indexes(conn, {"audit_log"})
        after = {ix["name"] for ix in sa.inspect(conn).get_indexes("audit_log")}
    engine.dispose()
    assert {"ix_audit_log_username", "ix_audit_log_action"} <= after


def test_heal_legacy_indexes_ignores_a_genuinely_missing_table(tmp_path):
    """A table not in the passed-in `tables` set (i.e. genuinely absent from the
    database, _create_missing_tables' job) must never be touched — no crash from trying
    to inspect or index a table that isn't there."""
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    with engine.connect() as conn:
        _heal_legacy_indexes(conn, set())  # nothing present at all
    engine.dispose()  # reaching here without raising is the assertion


# ---------------------------------------------------------------------------
# Stack-free execution proof: render the full chain to Postgres DDL offline
# ---------------------------------------------------------------------------
# Alembic's offline ("--sql") mode executes every op for real and renders the dialect DDL
# instead of hitting a server, so any op-level runtime error still raises here.

def test_chain_renders_complete_postgres_ddl_offline():
    import contextlib
    import io

    from alembic import command

    cfg = _alembic_config()
    # A sync postgres URL gives clean Postgres-dialect rendering; offline mode never
    # opens a connection, so pointing at localhost is safe.
    cfg.set_main_option("sqlalchemy.url", "postgresql://av_user:av_password@localhost/aether_vault")
    assert cfg.attributes.get("connection") is None  # offline path, not the startup path

    buf = io.StringIO()
    # Both capture mechanisms: alembic versions differ in whether they honor
    # Config.output_buffer or resolve sys.stdout.
    cfg.output_buffer = buf
    with contextlib.redirect_stdout(buf):
        command.upgrade(cfg, "head", sql=True)
    ddl = buf.getvalue()

    # The chain actually executed end-to-end and stamped itself as its final act:
    assert "CREATE TABLE alembic_version" in ddl
    assert "INSERT INTO alembic_version" in ddl

    # v1.2.0 autonomous-loop tables ride the same chain (0002):
    for table in ("runs", "run_commits", "events", "webhooks", "audit_log"):
        assert f"CREATE TABLE {table}" in ddl, f"offline DDL missing table {table}"

    # v1.2.2 delivery ledger rides the chain too (0003):
    assert "CREATE TABLE webhook_deliveries" in ddl
    for col in ("status_code", "signature", "env_snapshot_id", "next_retry_at"):
        assert col in ddl, f"offline DDL missing 0003 column {col}"

    # v1.2.5 webhook health tracking + avh publish pointer + audit indexes (0004):
    for col in ("last_success_at", "consecutive_failures", "disabled_reason", "avh_object_id"):
        assert col in ddl, f"offline DDL missing 0004 column {col}"
    assert "CREATE INDEX ix_audit_log_username" in ddl
    assert "CREATE INDEX ix_audit_log_action" in ddl

    # v1.3.0 runs.policy_outcome (0005):
    assert "policy_outcome" in ddl, "offline DDL missing 0005 column policy_outcome"

    # v1.3.1 RSI R1 (0006): runs.kind/improver_id + five new tables.
    assert "CREATE INDEX ix_runs_improver_id" in ddl
    for table in ("improver_versions", "change_sets", "policy_packs",
                  "canary_results", "project_freeze"):
        assert f"CREATE TABLE {table}" in ddl, f"offline DDL missing table {table}"
    for col in ("manifest_object_id", "chain_hash", "suite_object_id", "frozen"):
        assert col in ddl, f"offline DDL missing 0006 column {col}"

    # v1.3.1 RSI R2 (0007): runs.integrity_signals + four new tables.
    assert "integrity_signals" in ddl, "offline DDL missing 0007 column integrity_signals"
    for table in ("eval_suites", "eval_results", "eval_adapters", "tasks"):
        assert f"CREATE TABLE {table}" in ddl, f"offline DDL missing table {table}"
    for col in ("blind", "revealed", "scored_by", "difficulty"):
        assert col in ddl, f"offline DDL missing 0007 column {col}"

    # v1.3.1 RSI R3 (0008): runs.plan_id/budget_id/stop_reason + two new tables.
    for table in ("plans", "budgets"):
        assert f"CREATE TABLE {table}" in ddl, f"offline DDL missing table {table}"
    for col in ("compute_seconds_limit", "storage_bytes_used", "steps_used", "stop_reason"):
        assert col in ddl, f"offline DDL missing 0008 column {col}"

    # v1.3.1 RSI R5 (0010): three new tables — checked before R4's own assertion block so
    # the diff reads chronologically bottom-up like the chain itself (0010 depends on
    # 0009's schema existing, not the other way around; order here is cosmetic only).
    for table in ("sandbox_jobs", "tool_manifests", "action_logs"):
        assert f"CREATE TABLE {table}" in ddl, f"offline DDL missing table {table}"
    for col in ("driver", "exit_code", "improver_id"):
        assert col in ddl, f"offline DDL missing 0010 column {col}"

    # v1.3.1 RSI R4 (0009): runs.lessons_id + six new tables.
    for table in ("causal_links", "strategy_entries", "lessons", "reviews", "critiques",
                  "blackboard_entries"):
        assert f"CREATE TABLE {table}" in ddl, f"offline DDL missing table {table}"
    for col in ("effect_delta", "hyperparameters", "decision", "target_type", "objection", "claim"):
        assert col in ddl, f"offline DDL missing 0009 column {col}"

    # v1.3.2 enterprise identity (0011): eleven new tables + seeded roles/tenant.
    for table in ("tenants", "projects", "users", "user_identities", "groups",
                  "group_members", "roles", "role_bindings", "api_tokens",
                  "sso_providers", "sessions"):
        assert f"CREATE TABLE {table}" in ddl, f"offline DDL missing table {table}"
    for col in ("token_hash", "permissions", "subject_type", "external_id", "refresh_hash"):
        assert col in ddl, f"offline DDL missing 0011 column {col}"
    assert "INSERT INTO roles" in ddl, "offline DDL missing 0011 built-in role seed"
    assert "INSERT INTO tenants" in ddl, "offline DDL missing 0011 default tenant seed"

    # v1.3.2 tenant scoping, phase 1 (0012): tenant_id added to every pre-existing
    # tenant-scoped table plus the batched-backfill UPDATE.
    assert "ADD COLUMN tenant_id" in ddl, "offline DDL missing 0012 tenant_id column adds"
    assert "UPDATE commits SET tenant_id" in ddl, "offline DDL missing 0012 backfill"

    # v1.3.2 tenant scoping, phase 2 (0013): NOT NULL + FK + RLS policy.
    assert "ALTER TABLE commits ALTER COLUMN tenant_id SET NOT NULL" in ddl, \
        "offline DDL missing 0013 NOT NULL constraint"
    assert "ENABLE ROW LEVEL SECURITY" in ddl, "offline DDL missing 0013 RLS enable"
    assert "FORCE ROW LEVEL SECURITY" in ddl, "offline DDL missing 0013 RLS force"
    assert "CREATE POLICY tenant_isolation" in ddl, "offline DDL missing 0013 RLS policy"
    assert "app.bypass_rls" in ddl, "offline DDL missing 0013 bypass GUC in the policy"

    # v1.3.2 per-tenant CAS schema prerequisite (0014): objects/trees PK widening.
    assert "objects_pkey" in ddl, "offline DDL missing 0014 objects PK constraint work"
    assert "trees_pkey" in ddl, "offline DDL missing 0014 trees PK constraint work"
    assert "CREATE INDEX ix_objects_hash" in ddl, "offline DDL missing 0014 objects.hash index"
    assert "CREATE INDEX ix_trees_tree_hash" in ddl, "offline DDL missing 0014 trees.tree_hash index"

    # v1.3.2 RLS-superuser-gap fix (0015): non-superuser av_app role + grants.
    assert "CREATE ROLE av_app" in ddl, "offline DDL missing 0015 role creation"
    assert "NOSUPERUSER" in ddl, "offline DDL missing 0015 NOSUPERUSER clause"
    assert "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public" in ddl, \
        "offline DDL missing 0015 table grants"
    assert "ALTER DEFAULT PRIVILEGES" in ddl, "offline DDL missing 0015 default-privilege grants"

    # v1.3.3 audit-log hash-chaining (0016): the backfill loop is Python-side control
    # flow gated on is_offline_mode() (nothing to render offline, by design -- see that
    # migration's own comment), but the column DDL itself always renders.
    assert "ADD COLUMN chain_hash" in ddl, "offline DDL missing 0016 chain_hash column"
    assert "ADD COLUMN signature" in ddl, "offline DDL missing 0016 signature column"
    assert "ALTER TABLE audit_log ALTER COLUMN chain_hash SET NOT NULL" in ddl, \
        "offline DDL missing 0016 chain_hash NOT NULL constraint"

    # Every table from 0001_baseline exists in the rendered schema.
    for table in ("objects", "trees", "commits", "refs"):
        assert f"CREATE TABLE {table}" in ddl, f"offline DDL missing table {table}"

    # The columns that define post-create_all-era state (and the legacy heal map).
    for col in ("extra_parents", "chunks", "project_id", "root_tree_hash"):
        assert col in ddl, f"offline DDL missing column {col}"

    # Every index baseline declares — CREATE INDEX lines prove the op.f(...) calls ran.
    assert "CREATE INDEX ix_commits_parent_hash" in ddl
    assert "CREATE INDEX ix_commits_project_id" in ddl

    # Postgres-specific typing survived rendering: tags uses postgresql.ARRAY(String).
    assert "VARCHAR[]" in ddl

    # The refs → commits FK (the one deliberate FK in the schema) is present.
    assert "FOREIGN KEY" in ddl


def test_chain_renders_downgrade_ddl_offline_for_every_revision():
    """v1.3.0 (todo.md item 21): all five revisions define downgrade() — before this
    test, NOT ONE of them was ever executed by anything (upgrade-only offline test above,
    upgrade-only live test in test_server.py). This proves every revision's downgrade
    renders real, revision-specific DDL, one step at a time from head back to base."""
    import contextlib
    import io

    from alembic import command
    from alembic.script import ScriptDirectory

    cfg = _alembic_config()
    cfg.set_main_option("sqlalchemy.url", "postgresql://av_user:av_password@localhost/aether_vault")
    script = ScriptDirectory.from_config(cfg)
    chain = [rev.revision for rev in script.walk_revisions()]  # head -> base order
    assert chain == ["0030", "0029", "0028", "0027", "0026", "0025", "0024", "0023", "0022", "0021", "0020", "0019", "0018", "0017", "0016", "0015", "0014", "0013", "0012", "0011", "0010", "0009", "0008", "0007",
                     "0006", "0005", "0004", "0003", "0002", "0001"]

    # Revision-specific DDL each downgrade step must emit, in the order downgrade() drops
    # things — proves the rendered SQL is THIS revision's downgrade, not a no-op or a
    # copy-paste of the wrong one.
    expected_per_step = {
        "0030": ["DROP TABLE legal_holds"],
        "0029": ["DROP TABLE migration_certificates", "DROP TABLE migration_events", "DROP TABLE migration_identities", "DROP TABLE migration_jobs",
                 "DROP TABLE migration_batches", "DROP TABLE migration_connections"],
        "0028": ["DROP TABLE fabric_members", "DROP TABLE fabric_authorities"],
        "0027": ["DROP TABLE workload_tokens", "DROP TABLE workload_issuers"],
        "0026": ["DROP COLUMN blocks"],
        "0025": ["DROP COLUMN payload"],
        "0024": ["DROP COLUMN friend_applied_at"],
        "0023": ["DROP TABLE org_rules", "DROP TABLE comments", "DROP COLUMN deleted_at"],
        "0022": ["DROP TABLE subscriptions", "DROP TABLE workspace_invites"],
        "0021": ["DROP TABLE price_book", "DROP TABLE job_runs"],
        "0020": ["DROP TABLE accounts", "DROP COLUMN account_id", "DROP COLUMN family"],
        "0019": [],  # a data migration: nothing to render offline
        "0018": ["DROP COLUMN deleted_at", "DROP COLUMN suspended_at", "DROP COLUMN meta", "DROP COLUMN kind"],
        "0017": ["DROP INDEX", "ix_commits_project_timestamp"],
        "0016": ["DROP COLUMN signature", "DROP COLUMN chain_hash"],
        # No "DROP ROLE" here -- 0015's downgrade deliberately never drops the role
        # (cluster-wide object, unsafe from a per-database migration); see that
        # migration's own downgrade() docstring for the live finding.
        "0015": ["REVOKE ALL PRIVILEGES ON ALL TABLES", "REVOKE USAGE ON SCHEMA public"],
        "0014": ["DROP INDEX", "objects_pkey", "trees_pkey", "DROP COLUMN tenant_id"],
        "0013": ["DROP POLICY", "NO FORCE ROW LEVEL SECURITY", "DISABLE ROW LEVEL SECURITY",
                 "DROP CONSTRAINT"],
        "0012": ["DROP COLUMN tenant_id"],
        "0011": ["sessions", "sso_providers", "api_tokens", "role_bindings", "roles",
                 "group_members", "groups", "user_identities", "users", "projects",
                 "tenants"],
        "0010": ["action_logs", "tool_manifests", "sandbox_jobs"],
        "0009": ["blackboard_entries", "critiques", "reviews", "lessons",
                 "strategy_entries", "causal_links", "lessons_id"],
        "0008": ["budgets", "plans", "stop_reason", "budget_id", "plan_id"],
        "0007": ["tasks", "eval_adapters", "eval_results", "eval_suites", "integrity_signals"],
        "0006": ["project_freeze", "canary_results", "policy_packs", "change_sets",
                 "improver_versions", "improver_id", "kind"],
        "0005": ["policy_outcome"],
        "0004": ["disabled_reason", "consecutive_failures", "avh_object_id"],
        "0003": ["webhook_deliveries", "signature", "status_code"],
        "0002": ["audit_log", "webhooks", "events", "run_commits", "runs"],
        "0001": ["objects", "trees", "commits", "refs"],
    }

    for i, rev in enumerate(chain):
        target = chain[i + 1] if i + 1 < len(chain) else "base"
        buf = io.StringIO()
        cfg.output_buffer = buf
        with contextlib.redirect_stdout(buf):
            command.downgrade(cfg, f"{rev}:{target}" if target != "base" else f"{rev}:base", sql=True)
        ddl = buf.getvalue()
        for token in expected_per_step[rev]:
            assert token in ddl, f"downgrade {rev}->{target} DDL missing expected {token!r}:\n{ddl}"


def test_apply_schema_runs_inside_a_committing_transaction():
    """Guard for Probleme.md #70: `_apply_schema` must use engine.begin(), never
    engine.connect(). SQLAlchemy 2.0's commit-as-you-go means connect() ROLLS BACK at
    context exit, and Postgres honours that for DDL — four CI cycles executed every
    migration statement faithfully into a transaction that was then discarded. The
    SQLite-based suites cannot catch this class (the pysqlite driver auto-commits DDL),
    so this source-level invariant is the only stack-free guard available."""
    import inspect

    from python.av_server import database

    src = inspect.getsource(database._apply_schema)
    assert "engine.begin()" in src or "target_engine.begin()" in src, \
        "_apply_schema lost its committing transaction wrapper — migrations will roll back on Postgres"
    assert ".connect(" not in src, \
        "_apply_schema opened a plain connection; its implicit transaction rolls back on exit"
