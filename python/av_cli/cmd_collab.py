"""av comment / av alerts / av policy company — work together on a registry: comments, alerts and company rules."""
from __future__ import annotations

import json as _json
import os
from pathlib import Path
from urllib.parse import urlencode

import click

from av_engine.repo import load_config

from . import admin_http
from .core import current_output_mode, emit_json, ensure_repo, fail, resolve_remote

_KINDS = ("failed_run", "metric_change", "budget", "storage", "weekly_report", "migration_approval",
          "migration_finished", "migration_failed", "sync_conflict")


def _call(command: str, method: str, path: str, body: dict | None = None, missing: str = "Not found."):
    return admin_http.call(ensure_repo(), command, method, path, json_body=body, missing=missing)


def _done(command: str, data: dict, text: str) -> None:
    if current_output_mode() == "json":
        emit_json(None, command, data=data)
    else:
        click.echo(text)


# -- comments ----------------------------------------------------------------

@click.group()
def comment() -> None:
    """Comments on commits, runs and promotions."""


@comment.command(name="add")
@click.argument("target")
@click.argument("body")
@click.option("--kind", type=click.Choice(["commit", "run", "promotion"]), default="commit", show_default=True)
def comment_add(target: str, body: str, kind: str) -> None:
    """Say something about TARGET (a commit hash, run id or promotion event id). @name mentions a user."""
    data = _call("comment add", "POST", "/api/comments", {"target_kind": kind, "target_id": target, "body": body},
                 missing="Nothing to comment on there (is it pushed?).")
    _done("comment add", data, f"Comment {data['id']} added.")


@comment.command(name="list")
@click.argument("target", required=False)
@click.option("--resolved", is_flag=True, help="Include resolved comments.")
def comment_list(target: str | None, resolved: bool) -> None:
    """Open comments, of TARGET or of this project."""
    query = {"include_resolved": "true"} if resolved else {}
    query.update({"target_id": target} if target else {"project_id": load_config(ensure_repo())["project_id"]})
    rows = _call("comment list", "GET", f"/api/comments?{urlencode(query)}")
    _done("comment list", {"comments": rows}, "\n".join(
        f"{r['id']}  {r['target_kind']} {r['target_id'][:10]}  {r['author']}: {r['body']}"
        + ("  (resolved)" if r["resolved"] else "") for r in rows) or "No comments.")


@comment.command(name="resolve")
@click.argument("comment_id")
def comment_resolve(comment_id: str) -> None:
    """Mark a comment as dealt with."""
    data = _call("comment resolve", "POST", f"/api/comments/{comment_id}/resolve", {}, missing="No such comment.")
    _done("comment resolve", data, "Resolved.")


@comment.command(name="feed")
@click.option("--limit", default=20, show_default=True, type=click.IntRange(1, 500))
def comment_feed(limit: int) -> None:
    """What happened in this project lately."""
    project = load_config(ensure_repo())["project_id"]
    rows = _call("comment feed", "GET", f"/api/activity?{urlencode({'project_id': project, 'limit': limit})}")
    lines = []
    for row in rows:
        detail = row["detail"] or {}
        text = f"{detail.get('author')}: {detail.get('body')}" if row["kind"] == "comment" else \
            detail.get("message") or detail.get("ref") or detail.get("action") or ""
        lines.append(f"{row['ts'][:16]}  {row['kind']:<10} {text}")
    _done("comment feed", {"activity": rows}, "\n".join(lines) or "Nothing yet.")


# -- alerts ------------------------------------------------------------------

@click.group()
def alerts() -> None:
    """Alerts by email, Slack or Teams."""


@alerts.command(name="add")
@click.argument("kind", type=click.Choice(_KINDS))
@click.option("--channel", type=click.Choice(["email", "slack", "teams"]), required=True)
@click.option("--target", help="Email address, or AV_ALERT_URL / a prompt for a webhook address.")
@click.option("--metric", help="metric_change: which metric.")
@click.option("--percent", type=float, help="metric_change: smallest change; storage: how full.")
@click.option("--direction", type=click.Choice(["up", "down", "any"]), help="metric_change only.")
@click.option("--all-projects", is_flag=True, help="Not only this project.")
def alerts_add(kind, channel, target, metric, percent, direction, all_projects) -> None:
    """Add a rule. A Slack or Teams address is a secret: better pass it in AV_ALERT_URL than on the command line."""
    target = target or os.environ.get("AV_ALERT_URL")
    if not target:
        if current_output_mode() == "json":
            fail(None, "validation", "Give --target or set AV_ALERT_URL.", command="alerts add")
        target = click.prompt("Address", hide_input=channel != "email")
    config = {key: value for key, value in (("metric", metric), ("percent", percent), ("direction", direction))
              if value is not None}
    if kind == "storage" and "percent" in config:
        config["percent"] = int(config["percent"])
    body = {"kind": kind, "channel": channel, "target": target, "config": config}
    if not all_projects and kind != "storage":
        body["project_id"] = load_config(ensure_repo())["project_id"]
    data = _call("alerts add", "POST", "/api/alerts", body)
    _done("alerts add", data, f"Alert {data['id']} added.")


@alerts.command(name="list")
def alerts_list() -> None:
    """Every rule of this workspace."""
    rows = _call("alerts list", "GET", "/api/alerts")
    _done("alerts list", {"alerts": rows}, "\n".join(
        f"{r['id']}  {r['kind']:<14} {r['target']}  {_json.dumps(r['config']) if r['config'] else ''}".rstrip()
        for r in rows) or "No alerts.")


@alerts.command(name="remove")
@click.argument("alert_id")
def alerts_remove(alert_id: str) -> None:
    """Delete a rule."""
    data = _call("alerts remove", "DELETE", f"/api/alerts/{alert_id}", missing="No such alert.")
    _done("alerts remove", data, "Removed.")


@alerts.command(name="test")
@click.argument("alert_id")
def alerts_test(alert_id: str) -> None:
    """Send a test message through a rule."""
    data = _call("alerts test", "POST", f"/api/alerts/{alert_id}/test", {}, missing="No such alert.")
    _done("alerts test", data, "Queued; it arrives within a minute.")


# -- company rules -----------------------------------------------------------

@click.group(name="company")
def company() -> None:
    """Rules every project must meet (Enterprise)."""


@company.command(name="show")
def company_show() -> None:
    """The rules in force."""
    data = _call("policy company show", "GET", "/api/org-rules")
    _done("policy company show", data, _json.dumps(data["rules"], indent=2) if data["rules"] else "No company rules.")


@company.command(name="set")
@click.option("--require-review", is_flag=True)
@click.option("--require-canaries", is_flag=True)
@click.option("--require-signature", is_flag=True)
@click.option("--rule", "checks", multiple=True, metavar="METRIC OP VALUE",
              help='For example "val_loss < previous" or "accuracy >= 0.9".')
@click.option("--branch", "branches", multiple=True, help="Protected branches (default: main).")
@click.option("--driver-mode", "driver_modes", multiple=True, type=click.Choice(["read-only", "overlay", "commit", "writeback"]),
              help="AV Driver mounts may use these modes only.")
@click.option("--driver-signed-only", is_flag=True, help="AV Driver mounts signed commits only.")
@click.option("--driver-audit", is_flag=True, help="AV Driver reports mounts to the registry.")
@click.option("--driver-cache-gb", type=click.FloatRange(min=0, min_open=True))
@click.option("--driver-bandwidth-mbps", type=click.FloatRange(min=0, min_open=True))
@click.option("--migration", "migration_file", type=click.Path(exists=True, dir_okay=False),
              help="Rules for migrations (JSON): sources, targets, regions, max_bytes, verify and more.")
def company_set(require_review, require_canaries, require_signature, checks, branches, driver_modes, driver_signed_only,
                driver_audit, driver_cache_gb, driver_bandwidth_mbps, migration_file) -> None:
    """Replace the company rules."""
    promotion = []
    for text in checks:
        parts = text.split()
        try:
            metric, sign, baseline = parts
            promotion.append({"metric": metric, "operator": sign,
                              "baseline": baseline if baseline == "previous" else float(baseline)})
        except ValueError:
            fail(None, "validation", f"--rule '{text}' is not METRIC OP VALUE.", command="policy company set")
    rules = {"promotion": promotion}
    for name, on in (("require_review", require_review), ("require_canaries", require_canaries),
                     ("require_signature", require_signature)):
        if on:
            rules[name] = True
    if branches:
        rules["branches"] = list(branches)
    block = {k: v for k, v in (("modes", list(driver_modes)), ("signed_only", driver_signed_only), ("audit_mounts", driver_audit),
                               ("cache_gb", driver_cache_gb), ("bandwidth_mbps", driver_bandwidth_mbps)) if v}
    if block:
        rules["driver"] = block
    if migration_file:
        rules["migration"] = _rules_file("policy company set", migration_file)
    data = _call("policy company set", "PUT", "/api/org-rules", {"rules": rules})
    _done("policy company set", data, "Company rules saved. Projects can add to them, not loosen them.")


def _rules_file(command: str, path: str) -> dict:
    try:
        data = _json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        fail(None, "validation", f"cannot read {path}: {exc}", command=command)
    if not isinstance(data, dict):
        fail(None, "validation", f"{path} must hold a JSON object", command=command)
    return data


@company.command(name="test")
@click.argument("rules_file", type=click.Path(exists=True, dir_okay=False))
@click.option("--plan", "plan_file", required=True, type=click.Path(exists=True, dir_okay=False),
              help="A migration plan (JSON).")
@click.option("--source", default="", help="Where the plan reads from.")
@click.option("--target", default="", help="The project it writes to.")
def company_test(rules_file: str, plan_file: str, source: str, target: str) -> None:
    """What new rules would say to a migration plan. Nothing is saved."""
    command = "policy company test"
    data = _call(command, "POST", "/api/org-rules/test",
                 {"rules": {"migration": _rules_file(command, rules_file)}, "plan": _rules_file(command, plan_file),
                  "source": source, "target": target})
    _done(command, data, "\n".join(data["refusals"]) or "These rules allow the plan.")


@company.command(name="clear")
def company_clear() -> None:
    """Remove the company rules."""
    data = _call("policy company clear", "DELETE", "/api/org-rules")
    _done("policy company clear", data, "Company rules removed.")


# -- public model page -------------------------------------------------------

@click.group(name="page")
def page() -> None:
    """A public page and badge for this model: lineage and metrics, no files."""


@page.command(name="publish")
@click.option("--yes", "-y", is_flag=True, help="Do not ask first.")
def page_publish(yes: bool) -> None:
    """Make the current project's lineage and metrics public."""
    project = load_config(ensure_repo())["project_id"]
    if not yes:
        if current_output_mode() == "json":
            fail(None, "validation", "Publishing makes lineage and metrics public: confirm with --yes.",
                 command="page publish")
        click.confirm("Anyone with the link will see the version list and metrics. Publish?", abort=True)
    data = _call("page publish", "POST", "/api/public-pages", {"project_id": project},
                 missing="Push the project first.")
    base = resolve_remote(ensure_repo())[0]
    _done("page publish", {**data, "url": base + data["path"]},
          f"Public: {base}{data['path']}\nBadge: {base}{data['path']}/badge.svg")


@page.command(name="list")
def page_list() -> None:
    """This workspace's public pages."""
    rows = _call("page list", "GET", "/api/public-pages")
    _done("page list", {"pages": rows}, "\n".join(
        f"{r['project_id']}  {r['path']}  {'published' if r['published'] else 'withdrawn'}  reports: {r['reports']}"
        for r in rows) or "No public pages.")


@page.command(name="withdraw")
def page_withdraw() -> None:
    """Take the current project's page offline."""
    project = load_config(ensure_repo())["project_id"]
    data = _call("page withdraw", "DELETE", f"/api/public-pages/{project}", missing="This project has no public page.")
    _done("page withdraw", data, "Withdrawn.")
