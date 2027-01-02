"""`av_server.server`: the old name of the server module, now spread over `app`, `routes` and `services`."""
from __future__ import annotations

import ast
import importlib
import sys
from pathlib import Path

import pytest

pytest.importorskip("fastapi", reason="server extras not installed")

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _routes import all_routes  # noqa: E402
from av_server import app, models, server  # noqa: E402

from av_server import tablebase as base  # noqa: E402
from av_server.models import activity, identity, workspace  # noqa: E402
from av_areas.vault.server import tables as vault_tables  # noqa: E402
from av_server.routes import events, system  # noqa: E402
from av_areas.vault.server import commits, objects, repository  # noqa: E402
from av_areas.accounts.server import (  # noqa: E402
    launch_check, licenses, platform_admin, price_book, scim, sso_providers, support, tenants, trials, users,
)
from av_areas.accounts.server.accounts import data, registration, signin, teams  # noqa: E402
from av_areas.accounts.server.billing import programs, routes as billing_routes  # noqa: E402
from av_server.services import auth, background, cursors, idle, limits, quota, settings, store, trees  # noqa: E402
from av_server.services import events as event_service  # noqa: E402
from av_areas.registry import ROUTES as AREA_ROUTES  # noqa: E402
from av_areas.runs.server import routes as runs  # noqa: E402
from av_areas.runs.server import service as run_service  # noqa: E402
from av_areas.runs.server import tables as run_tables  # noqa: E402
from av_areas.research.server import routes as research_routes  # noqa: E402
from av_areas.research.server import tables as research_tables  # noqa: E402
from av_areas.evaluation.server import routes as evaluation_routes  # noqa: E402
from av_areas.evaluation.server import service as evaluation_service  # noqa: E402
from av_areas.evaluation.server import tables as evaluation_tables  # noqa: E402
from av_areas.agents.server import tables as agents_tables  # noqa: E402
from av_areas.sandbox.server import routes as sandbox_routes  # noqa: E402
from av_areas.sandbox.server import tables as sandbox_tables  # noqa: E402
from av_areas.agents.server.routes import control, improvers, knowledge  # noqa: E402
from av_areas.governance.server.routes import audit as audit_log  # noqa: E402
from av_areas.governance.server.routes import compliance, holds, trash  # noqa: E402
from av_areas.governance.server import tables as governance_tables  # noqa: E402
from av_areas.accounts.server import tables as account_tables  # noqa: E402
from av_areas.integrations.server.routes import migration, migration_admin, webhooks  # noqa: E402
from av_areas.integrations.server import tables as integrations_tables  # noqa: E402


def test_every_name_is_still_there_and_read_from_the_part_that_has_it(monkeypatch):
    assert server.app is app.app and server.VERIFY_COMMIT_HASH is limits.VERIFY_COMMIT_HASH
    assert "push_commit" in dir(server)
    monkeypatch.setattr(idle, "_last_other_request", 5.0)
    assert server._last_other_request == 5.0
    assert not hasattr(server, "no_such_name")


def test_a_patch_reaches_every_part_and_is_undone():
    before = limits.MAX_TAGS
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(server, "MAX_TAGS", 3)
        assert (server.MAX_TAGS, limits.MAX_TAGS, commits.MAX_TAGS) == (3, 3, 3)
        patch.setattr(server, "MAX_TAGS", 4)
        assert commits.MAX_TAGS == 4
    assert (server.MAX_TAGS, limits.MAX_TAGS, commits.MAX_TAGS) == (before,) * 3
    with pytest.raises(AttributeError):
        del server.MAX_METRICS  # never set here, so there is nothing to undo
    assert commits.MAX_METRICS


def test_a_name_of_its_own_behaves_as_in_any_module():
    server.only_here = 1
    assert server.only_here == 1
    del server.only_here
    assert not hasattr(server, "only_here")


ROUTE_FILES = {
    audit_log: "/api/admin/audit", commits: "/api/commits", evaluation_routes: "/api/eval/suites", events: "/api/events",
    improvers: "/api/improvers", knowledge: "/api/strategy", research_routes: "/api/causal-links", objects: "/api/objects/{hash}",
    control: "/api/freeze/{project_id}", repository: "/api/refs/{ref_name:path}", runs: "/api/runs", sandbox_routes: "/api/sandbox/jobs",
    sso_providers: "/api/sso-providers", system: "/api/health", tenants: "/api/tokens", users: "/api/users",
    webhooks: "/api/webhooks", compliance: "/api/compliance/export", holds: "/api/holds", trash: "/api/trash",
    migration: "/api/migration/batches", migration_admin: "/api/migration/identities",
    registration: "/api/account/signup", signin: "/api/account/login", teams: "/api/account/invites",
    data: "/api/account/export", trials: "/api/account/trial", billing_routes: "/api/billing/status",
    programs: "/api/billing/referral", licenses: "/api/licenses", platform_admin: "/api/platform/staff",
    support: "/api/support/tickets", price_book: "/api/platform/prices", launch_check: "/api/platform/launch-check",
    scim: "/scim/v2/Users",
}
SERVICES = {
    auth: "require_scope", evaluation_service: "_reviewable_target", background: "lifespan", cursors: "_encode_id_cursor", event_service: "_emit_event",
    idle: "others_idle_seconds", limits: "_env_cap", quota: "_storage_full", run_service: "_fetch_run",
    settings: "_installed_version", store: "_object_exists", trees: "validate_ref_name",
}


def test_every_route_file_serves_its_topic():
    served = {(route.path, route.endpoint.__module__) for route in all_routes(app.app.routes) if hasattr(route, "endpoint")}
    missing = [(module.__name__, path) for module, path in ROUTE_FILES.items() if (path, module.__name__) not in served]
    assert not missing
    files = {f"av_server.routes.{p.stem}" for p in Path(app.__file__).parent.joinpath("routes").glob("[!_]*.py")
             if "sys.modules[__name__]" not in p.read_text(encoding="utf-8")}  # a moved file keeps its old name only
    of_areas = set()
    for entry in AREA_ROUTES:  # an area's routes are a folder of modules, or one module that has or lists them
        module = importlib.import_module(entry.partition(":")[0])
        of_areas |= ({f"{module.__name__}.{p.stem}" for p in Path(module.__path__[0]).glob("[!_]*.py")}
                     if hasattr(module, "__path__") else {r.endpoint.__module__ for r in all_routes(module.router.routes)})
    assert files | of_areas == {module.__name__ for module in ROUTE_FILES}


def test_every_service_holds_what_it_says():
    for module, name in SERVICES.items():
        assert getattr(module, name).__module__ == module.__name__ and getattr(server, name) is getattr(module, name)


def test_imports_only_go_down():
    """A service never imports a route or the app; a route file never imports the app or another route file."""
    root = Path(app.__file__).parent
    wrong = []
    for folder, forbidden in (("services", {"routes", "app", "server"}), ("routes", {"routes", "app", "server"})):
        for path in root.joinpath(folder).glob("[!_]*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.ImportFrom) and node.level == 2:
                    names = {node.module.split(".")[0]} if node.module else {alias.name for alias in node.names}
                    wrong += [f"{folder}/{path.name} imports {name}" for name in names & forbidden]
                elif isinstance(node, ast.ImportFrom) and node.level == 1 and folder == "routes":
                    wrong.append(f"{folder}/{path.name} imports a route file")
    assert not wrong


def test_every_table_file_is_re_exported():
    of_areas = (vault_tables, run_tables, research_tables, evaluation_tables, agents_tables, sandbox_tables,
                governance_tables, integrations_tables, account_tables)
    files = (activity, base, identity, workspace, *of_areas)
    folder = Path(models.__file__).parent
    own = {p.stem for p in folder.glob("[!_]*.py") if "sys.modules[__name__]" not in p.read_text(encoding="utf-8")}
    assert own == {m.__name__.rsplit(".", 1)[1] for m in files if m not in (*of_areas, base)}
    assert len(list(folder.parents[1].glob("av_areas/*/server/tables.py"))) == len(of_areas)  # all listed above
    tables = {}
    for module in files:
        for name, value in vars(module).items():
            if isinstance(value, type) and value.__module__ == module.__name__:
                assert getattr(models, name) is value
                tables[value.__tablename__] = value
    assert set(tables) == set(models.Base.metadata.tables)
    assert set(models.PLATFORM_TABLES) | set(models.WORKSPACE_TABLES) <= set(tables)
