"""Legal holds and the trash, as the registry keeps them."""
from __future__ import annotations

from av_core.errors import AVError
from av_engine import remote
from av_engine.callsite import repository

from .. import contracts


def _call(context, what: str, method: str, path: str, **request):
    return remote.administer(remote.registry(repository(context)), method, path, what=what, **request)


def _project_id(context, what: str, name: str) -> str:
    """NAME is a project's name or id; a name used by two projects must be given as an id."""
    projects = _call(context, what, "GET", "/api/projects")["projects"]
    matches = [p["project_id"] for p in projects if p["project_id"] == name] \
        or [p["project_id"] for p in projects if p["project_name"] == name]
    if not matches:
        raise AVError("validation", f"No project '{name}' on the registry.")
    if len(set(matches)) > 1:
        raise AVError("validation", f"'{name}' names several projects; give the id: {', '.join(sorted(set(matches)))}")
    return matches[0]


def set_hold(request: contracts.SetHold, context) -> dict:
    project_id = _project_id(context, "hold set", request.project)
    return _call(context, "hold set", "POST", f"/api/holds/{project_id}", json={"reason": request.reason})


def holds(request: contracts.ListHolds, context) -> dict:
    return {"holds": _call(context, "hold list", "GET", "/api/holds",
                           params={"released": "true"} if request.released else None)}


def show(request: contracts.OneProject, context) -> dict:
    project_id = _project_id(context, "hold show", request.project)
    return _call(context, "hold show", "GET", f"/api/holds/{project_id}")


def release(request: contracts.SetHold, context) -> dict:
    project_id = _project_id(context, "hold release", request.project)
    return _call(context, "hold release", "POST", f"/api/holds/{project_id}/release",
                 json={"reason": request.reason}, missing=f"'{request.project}' is not held.")


def delete_project(request: contracts.OneProject, context) -> dict:
    """`context.extra["confirm"]()`, when given, is asked once the project is known; it ends the call to refuse."""
    project_id = _project_id(context, "project delete", request.project)
    confirm = context.extra.get("confirm")
    if confirm:
        confirm()
    return _call(context, "project delete", "DELETE", f"/api/projects/{project_id}",
                 missing=f"No project '{request.project}'.")


def trash_items(request: contracts.Nothing, context) -> dict:
    return {"items": _call(context, "trash list", "GET", "/api/trash")}


def restore(request: contracts.OneItem, context) -> dict:
    return _call(context, "trash restore", "POST", f"/api/trash/{request.trash_id}/restore",
                 missing="Not in the trash.")


def empty(request: contracts.Nothing, context) -> dict:
    return _call(context, "trash empty", "POST", "/api/trash/empty")
