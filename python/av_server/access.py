"""Request-wide access rules that run before route checks: read-only roles, project roles, platform staff and
what the cloud edition requires of a push.

Kept apart from `server.py` so the rules can be tested on their own."""
from __future__ import annotations

from fastapi import HTTPException, Request
from sqlalchemy import or_, select

from . import authz, edition, identity, models, plan_state
from .database import async_session_factory

PLATFORM_ROLES = ("developer", "admin")

#: POSTs that only read, and routes where callers act on their own account.
# POSTs that change no project data: a grant is a signature over what the caller may read, an event an audit entry.
_DRIVER_READS = ("/api/fabric/grant", "/api/driver/events")
_READ_ONLY_WRITES_ALLOWED = ("/api/sync/batch-objects", "/api/sync/batch-download", "/api/account/", "/api/auth/",
                             *_DRIVER_READS)

#: A caller with only project roles may call these without naming a project.
_PROJECT_FREE_PATHS = ("/api/health", "/api/ready", "/api/projects", "/api/tenants/me", "/api/pricing")
_PROJECT_FREE_PREFIXES = ("/api/auth/", "/api/account/", "/api/objects/", "/api/sync/batch-")

#: Path parameter -> model whose `project_id` says which project an id route belongs to.
_ID_PARAMS = {
    "run_id": "DBRun", "improver_id": "DBImproverVersion", "cs_id": "DBChangeSet", "pack_id": "DBPolicyPack",
    "suite_id": "DBEvalSuite", "result_id": "DBEvalResult", "task_id": "DBTask", "plan_id": "DBPlan",
    "budget_id": "DBBudget", "lessons_id": "DBLessons", "critique_id": "DBCritique",
    "entry_id": "DBBlackboardEntry", "job_id": "DBSandboxJob", "manifest_id": "DBToolManifest",
    "log_id": "DBActionLog", "webhook_id": "DBWebhook", "comment_id": "DBComment",
}
_COMMIT_PARAMS = ("hash", "base_hash", "target_hash")

#: Write routes that take their project from the JSON body. A project role counts only on a route that acts on a project:
#: these, one with a project, ref, commit or record in its path, or one that filters by `project_id`. Anywhere else a
#: request naming a project must not borrow that project's permissions for the whole workspace.
_BODY_PROJECT_ROUTES = frozenset({
    "/api/action-logs", "/api/blackboard", "/api/budgets", "/api/canary-results", "/api/causal-links", "/api/change-sets",
    "/api/comments", "/api/commits", "/api/critiques", "/api/driver/events", "/api/eval/adapters", "/api/eval/results",
    "/api/eval/suites", "/api/fabric/grant", "/api/improvers", "/api/lessons", "/api/plans", "/api/policy-packs",
    "/api/reviews", "/api/runs", "/api/sandbox/jobs", "/api/strategy", "/api/tasks", "/api/tool-manifests", "/api/webhooks",
})


def _principal(request: Request) -> identity.Principal:
    return getattr(request.state, "principal", None) or identity.anonymous_principal()


async def _json_body(request: Request) -> dict:
    """The JSON object of a write request; never reads an upload (any other content type) into memory."""
    if request.method not in ("POST", "PUT", "PATCH"):
        return {}
    if "json" not in request.headers.get("content-type", ""):
        return {}
    try:
        body = await request.json()
    except Exception:
        return {}
    return body if isinstance(body, dict) else {}


def project_of_ref(ref_name: str) -> str | None:
    return ref_name.split("/", 1)[0] if "/" in ref_name else None


async def named_project(request: Request) -> str | None:
    """The project the request names itself: path, query, ref name or JSON body. Every place that names one must name the
    same: the access checks read one of them and a route may read another, so two different names are refused."""
    params = request.path_params
    named = [params.get("project_id"), *request.query_params.getlist("project_id")]
    if "ref_name" in params:
        named.append(project_of_ref(params["ref_name"]))
    named.append((await _json_body(request)).get("project_id"))
    found = list(dict.fromkeys(item for item in named if item and isinstance(item, str)))
    if len(found) > 1:
        raise HTTPException(status_code=422, detail="the request names more than one project")
    return found[0] if found else None


#: Fields of a create request that point at a record, which then has to be the caller's too.
_BODY_REFERENCES = {"improver_id": "DBImproverVersion", "parent_id": "DBImproverVersion", "suite_id": "DBEvalSuite",
                    "run_id": "DBRun", "parent_run_id": "DBRun", "plan_id": "DBPlan", "budget_id": "DBBudget",
                    "prev_id": "DBPolicyPack"}
#: (field, the field naming its kind, kind -> model and column)
_TYPED_REFERENCES = (
    ("target_id", "target_type", {"change_set": ("DBChangeSet", "id"), "improver": ("DBImproverVersion", "id")}),
    ("cause_ref", "cause_type", {"change_set": ("DBChangeSet", "id"), "commit": ("DBCommit", "hash")}),
    ("scope_ref", "scope", {"run": ("DBRun", "id")}),
)
#: Routes that take the project from what they act on and never look at a `project_id` in the request.
_TARGET_DECIDES = frozenset({"/api/critiques", "/api/reviews"})


async def _referenced_projects(request: Request, tenant_id: str | None) -> list[str]:
    body = await _json_body(request)
    refs = [(model, "id", body[key]) for key, model in _BODY_REFERENCES.items() if isinstance(body.get(key), str)]
    for field, kind, models_by_kind in _TYPED_REFERENCES:
        value, named_kind = body.get(field), body.get(kind)
        if isinstance(value, str) and isinstance(named_kind, str) and named_kind in models_by_kind:
            refs.append((*models_by_kind[named_kind], value))
    found = [await _project_of_row(model_name, column, value, tenant_id) for model_name, column, value in refs]
    return [item for item in found if item]


def _takes_a_project(request: Request) -> bool:
    """For a route with no record in its path: whether what it does is about one project."""
    route = request.scope.get("route")
    if "project_id" in request.path_params or "ref_name" in request.path_params:
        return True
    dependant = getattr(route, "dependant", None)
    if any(param.alias == "project_id" for param in getattr(dependant, "query_params", ())):
        return True
    return request.method in authz.WRITE_METHODS and getattr(route, "path", None) in _BODY_PROJECT_ROUTES


async def projects_of(request: Request) -> list[str]:
    """The projects a request acts on; none for a route about the whole workspace, whatever it names. A record in the path
    belongs to the project of its row and only that (two commits can be two projects; a row without a project belongs to
    the workspace)."""
    named = await named_project(request)
    params = request.path_params
    tenant_id = _principal(request).tenant_id
    rows: list[tuple[str, str, str]] = [(model_name, "id", params[name]) for name, model_name in _ID_PARAMS.items()
                                        if name in params][:1]
    route = request.scope.get("route")
    if not rows and route is not None and route.path.startswith("/api/commits/"):
        rows = [("DBCommit", "hash", params[name]) for name in _COMMIT_PARAMS if name in params]
    if "trash_id" in params:
        item = await _project_of_row("DBTrashItem", "id", params["trash_id"], tenant_id, "payload")
        return [item["project_id"]] if item and item.get("project_id") else []
    if rows:
        found = [await _project_of_row(model_name, column, value, tenant_id) for model_name, column, value in rows]
        if any(item != MISSING for item in found):
            projects = [item for item in found if item]
            # a record attached to this one (a plan to a run) has to be the caller's too
            referenced = await _referenced_projects(request, tenant_id) if projects and request.method in authz.WRITE_METHODS else []
            return list(dict.fromkeys(projects + referenced))
        return [named] if named else []  # there is no such record: the route says so itself
    projects = [named] if named and _takes_a_project(request) else []
    path = getattr(route, "path", None)
    if request.method in authz.WRITE_METHODS and path in _BODY_PROJECT_ROUTES:
        referenced = await _referenced_projects(request, tenant_id)
        if path in _TARGET_DECIDES and referenced:
            projects = []
        projects = list(dict.fromkeys(projects + referenced))
    return projects


MISSING = ""  # no such record, as against a record that belongs to no project (None)


async def _project_of_row(model_name: str, column: str, value: str, tenant_id: str | None, read: str = "project_id"):
    model = getattr(models, model_name)
    async with async_session_factory() as db:
        db.info["tenant_id"] = tenant_id  # row-level security hides other workspaces' rows
        row = (await db.execute(select(getattr(model, read)).where(getattr(model, column) == value))).first()
        return MISSING if row is None else row[0]


def _deny(required: str) -> HTTPException:
    return HTTPException(status_code=403, detail={"error": "scope_denied", "required_scope": required})


def _checks_a_scope(request: Request) -> bool:
    """True when the route has its own scope check, which refuses readers and names the missing scope."""
    dependant = getattr(request.scope.get("route"), "dependant", None)
    return any("_scope" in getattr(d.call, "__qualname__", "") for d in getattr(dependant, "dependencies", ()))


def _exempt(path: str, allowed: tuple[str, ...]) -> bool:
    return any(path == item or (item.endswith(("/", "-")) and path.startswith(item)) for item in allowed)


#: Writes that stay open when a plan has ended: the account, paying, asking for help and fetching data.
_PLAN_FREE_PATHS = ("/api/account/", "/api/auth/", "/api/billing/", "/api/support/", "/api/licenses/", "/api/tenants",
                    "/api/admin/", "/api/sync/batch-objects", "/api/sync/batch-download", *_DRIVER_READS)


async def enforce_plan_state(request: Request) -> None:
    """Global dependency: an ended plan makes its workspace read-only. Deleting stays allowed."""
    principal = _principal(request)
    tenant_id = principal.tenant_id
    if tenant_id is None or request.method not in ("POST", "PUT", "PATCH") or _exempt(request.url.path, _PLAN_FREE_PATHS):
        return
    if edition.is_cloud() and tenant_id == models.DEFAULT_TENANT_ID:
        return  # the operator's own workspace
    state = await plan_state.state_of(tenant_id, principal.platform_role)
    if state is not None and state.read_only:
        raise HTTPException(status_code=403, detail={"error": "plan_required", "reason": state.reason})


async def enforce_access(request: Request) -> None:
    """Global dependency. Adds project-role scopes for the targeted project, keeps project-only callers inside
    their projects, refuses writes by read-only callers and project-less pushes in the cloud."""
    principal = _principal(request)
    if principal.auth_method == "workload":
        return  # the workload allow-list (`workload.guard`) has already decided, and it is stricter than any role
    path, method = request.url.path, request.method
    write = method in authz.WRITE_METHODS
    cloud = edition.is_cloud()

    if cloud and write and path == "/api/commits" and not await named_project(request):
        raise HTTPException(status_code=422, detail="project_id is required")
    if cloud and write and path.startswith("/api/refs/") and not project_of_ref(request.path_params.get("ref_name", "")):
        raise HTTPException(status_code=422, detail="ref names are <project_id>/<name>")

    grants = principal.project_grants
    granted, token_scopes = list(principal.granted), principal.token_scopes
    if grants:
        projects = await projects_of(request)
        # one project outside the caller's own decides for the whole request
        project = next((item for item in projects if item not in grants), projects[0] if projects else None)
        if project in grants:
            granted += grants[project]
            request.state.scopes = authz.effective_scopes(granted, token_scopes) or ["read"]
        elif principal.project_restricted:
            _refuse_outside_projects(request, project, write)
            granted = [p for perms in grants.values() for p in perms]

    if (write and not _exempt(path, _READ_ONLY_WRITES_ALLOWED) and not _checks_a_scope(request)
            and authz.is_read_only(granted, token_scopes, strict=cloud)):
        raise _deny("write")


def _refuse_outside_projects(request: Request, project: str | None, write: bool) -> None:
    if project is None and _exempt(request.url.path, _PROJECT_FREE_PATHS + _PROJECT_FREE_PREFIXES):
        return
    if write:
        raise _deny("project")
    if project is None:
        raise _deny("project")
    raise HTTPException(status_code=404, detail="Project not found")


async def admin_user_ids(db, tenant_id: str, without_binding: str | None = None) -> set:
    """Active users of the tenant whose role bindings include `admin` or the wildcard."""
    Role, Binding, User = models.DBRole, models.DBRoleBinding, models.DBUser
    roles = (await db.execute(select(Role).where(or_(Role.tenant_id.is_(None), Role.tenant_id == tenant_id)))).scalars().all()
    admin_roles = {r.id for r in roles if authz.WILDCARD in (r.permissions or []) or "admin" in (r.permissions or [])}
    if not admin_roles:
        return set()
    query = select(Binding.subject_id).where(Binding.tenant_id == tenant_id, Binding.subject_type == "user",
                                             Binding.role_id.in_(admin_roles))
    if without_binding:
        query = query.where(Binding.id != without_binding)
    bound = (await db.execute(query)).scalars().all()
    if not bound:
        return set()
    active = (await db.execute(
        select(User.id).where(User.tenant_id == tenant_id, User.id.in_(set(bound)), User.status == "active",
                              User.deleted_at.is_(None))
    )).scalars().all()
    return set(active)


async def refuse_losing_last_admin(db, tenant_id: str, user_id: str, action: str) -> None:
    """422 when `action` on this user would leave the tenant without any active admin."""
    admins = await admin_user_ids(db, tenant_id)
    if authz.last_admin_blocks_delete(user_id in admins, len(admins - {user_id})):
        raise HTTPException(status_code=422, detail=f"cannot {action} the last admin of this tenant")


def require_platform(role: str):
    """Route dependency for server-wide actions. Platform roles are not scopes, so `*` never grants them;
    on a self-hosted server an admin of the default tenant (or an anonymous caller, as before) also passes."""
    rank = PLATFORM_ROLES.index(role)

    async def _dependency(request: Request) -> None:
        principal = _principal(request)
        if principal.platform_role in PLATFORM_ROLES and PLATFORM_ROLES.index(principal.platform_role) >= rank:
            if edition.is_cloud() and not principal.two_step:
                raise HTTPException(status_code=403, detail={"error": "two_step_required"})
            return
        scopes = getattr(request.state, "scopes", None)
        if not edition.is_cloud() and principal.tenant_id in (None, models.DEFAULT_TENANT_ID) and authz.has_scope(scopes, "admin"):
            return
        raise _deny(f"platform:{role}")

    return _dependency
