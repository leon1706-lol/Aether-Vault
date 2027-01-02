"""Comments, the activity feed, alert rules and the public model page, as the registry keeps them."""
from __future__ import annotations

from urllib.parse import urlencode

from av_engine import remote
from av_engine.callsite import repository
from av_engine.repo import load_config, resolve_remote

from .. import contracts


def _call(context, what: str, method: str, path: str, **request):
    return remote.administer(remote.registry(repository(context)), method, path, what=what, **request)


def _project(context) -> str:
    return load_config(repository(context))["project_id"]


def add_comment(request: contracts.AddComment, context) -> dict:
    return _call(context, "comment add", "POST", "/api/comments",
                 json={"target_kind": request.kind, "target_id": request.target, "body": request.body},
                 missing="Nothing to comment on there (is it pushed?).")


def comments(request: contracts.ListComments, context) -> dict:
    query = {"include_resolved": "true"} if request.resolved else {}
    query.update({"target_id": request.target} if request.target else {"project_id": _project(context)})
    return {"comments": _call(context, "comment list", "GET", f"/api/comments?{urlencode(query)}")}


def resolve_comment(request: contracts.OneComment, context) -> dict:
    return _call(context, "comment resolve", "POST", f"/api/comments/{request.comment_id}/resolve", json={},
                 missing="No such comment.")


def feed(request: contracts.CommentFeed, context) -> dict:
    query = urlencode({"project_id": _project(context), "limit": request.limit})
    return {"activity": _call(context, "comment feed", "GET", f"/api/activity?{query}")}


def add_alert(request: contracts.AddAlert, context) -> dict:
    """A storage rule is about the workspace, so it never names a project."""
    config = {key: value for key, value in (("metric", request.metric), ("percent", request.percent),
                                            ("direction", request.direction)) if value is not None}
    if request.kind == "storage" and "percent" in config:
        config["percent"] = int(config["percent"])
    body = {"kind": request.kind, "channel": request.channel, "target": request.target, "config": config}
    if not request.all_projects and request.kind != "storage":
        body["project_id"] = _project(context)
    return _call(context, "alerts add", "POST", "/api/alerts", json=body)


def alert_rules(request: contracts.Nothing, context) -> dict:
    return {"alerts": _call(context, "alerts list", "GET", "/api/alerts")}


def remove_alert(request: contracts.OneAlert, context) -> dict:
    return _call(context, "alerts remove", "DELETE", f"/api/alerts/{request.alert_id}", missing="No such alert.")


def test_alert(request: contracts.OneAlert, context) -> dict:
    return _call(context, "alerts test", "POST", f"/api/alerts/{request.alert_id}/test", json={},
                 missing="No such alert.")


def publish_page(request: contracts.Nothing, context) -> dict:
    """`context.extra["confirm"]()`, when given, is asked once the project is known; it ends the call to refuse."""
    project = _project(context)
    confirm = context.extra.get("confirm")
    if confirm:
        confirm()
    data = _call(context, "page publish", "POST", "/api/public-pages", json={"project_id": project},
                 missing="Push the project first.")
    return {**data, "url": resolve_remote(repository(context))[0] + data["path"]}


def pages(request: contracts.Nothing, context) -> dict:
    return {"pages": _call(context, "page list", "GET", "/api/public-pages")}


def withdraw_page(request: contracts.Nothing, context) -> dict:
    return _call(context, "page withdraw", "DELETE", f"/api/public-pages/{_project(context)}",
                 missing="This project has no public page.")
