"""Support tickets of paid plans, permission for support to read, and the redacted diagnostics bundle."""
from __future__ import annotations

import datetime
import json
import re
import subprocess
from pathlib import Path

from av_areas.integrations.service import migrations
from av_core import _version
from av_core.errors import AVError
from av_engine import account_api, remote
from av_engine.callsite import repository
from av_engine.repo import load_config

from .. import contracts

class TokenLeak(RuntimeError):
    """A token was about to land in the bundle: a bug in `redact()`."""


ATTACH_LIMIT = 190_000
_SENSITIVE_KEY_RE = re.compile(r"(token|password|secret|key)", re.IGNORECASE)


def _call(command: str, method: str, path: str, body: dict | None = None):
    _, entry, token = account_api.account_token(None, command)
    return account_api.call(entry["url"], method, path, token=token, json_body=body, command=command)


def attachment(directory: str) -> dict:
    """The files `av support-bundle` wrote, as one attachment."""
    files = {p.name: p.read_text(encoding="utf-8", errors="replace")
             for p in sorted(Path(directory).iterdir()) if p.is_file()}
    if not files or len(json.dumps(files)) > ATTACH_LIMIT:
        raise AVError("validation", "The folder is empty or too large to attach.")
    return files


def create_ticket(request: contracts.NewTicket, context) -> dict:
    payload = {"subject": request.subject, "body": request.body}
    if request.attachment:
        payload["attachment"] = request.attachment
    return _call("support ticket create", "POST", "/api/support/tickets", payload)


def list_tickets(request: contracts.Nothing, context) -> dict:
    return {"tickets": _call("support ticket list", "GET", "/api/support/tickets")}


def show_ticket(request: contracts.OneTicket, context) -> dict:
    return _call("support ticket show", "GET", f"/api/support/tickets/{request.ticket_id}")


def reply(request: contracts.TicketReply, context) -> dict:
    return _call("support ticket reply", "POST", f"/api/support/tickets/{request.ticket_id}/reply",
                 {"body": request.body})


def close(request: contracts.OneTicket, context) -> dict:
    return _call("support ticket close", "POST", f"/api/support/tickets/{request.ticket_id}/close", {})


def grant(request: contracts.SupportGrant, context) -> dict:
    return _call("support grant", "POST", "/api/support/grant", {"hours": request.hours})


def revoke(request: contracts.Nothing, context) -> dict:
    return _call("support revoke", "DELETE", "/api/support/grant")


def grant_status(request: contracts.Nothing, context) -> dict:
    return _call("support status", "GET", "/api/support/grant")


def redact(value):
    """Dict values under a credential-shaped key are replaced, at any depth."""
    if isinstance(value, dict):
        return {k: ("***REDACTED***" if _SENSITIVE_KEY_RE.search(k) and v else redact(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


def _optional(command: list[str]) -> str:
    """Missing tooling is itself a finding, never a reason to stop the bundle."""
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=10)
        return result.stdout.strip() or result.stderr.strip()
    except Exception as exc:
        return f"(unavailable: {exc})"


def _answer(client, path: str) -> dict:
    try:
        resp = remote.send(client, "get", path, timeout=5)
        return {"status_code": resp.status_code, "body": resp.json()}
    except Exception as exc:
        return {"error": str(exc)}


def bundle(request: contracts.SupportBundle, context) -> dict:
    """Writes `bundle.json` without any token, password or secret. `context.extra["probes"](root)` measures the
    repository's speed."""
    repo_root = repository(context)
    cfg = load_config(repo_root)
    client = remote.registry(repo_root)
    stamp = datetime.datetime.now(datetime.timezone.utc)
    out = Path(request.output_dir or f"av-support-bundle-{stamp.strftime('%Y%m%dT%H%M%SZ')}")
    out.mkdir(parents=True, exist_ok=True)
    found: dict = {
        "generated_at": stamp.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "cli_version": getattr(_version, "__version__", "dev"),
        "remote_url": cfg.get("remote_url"),
        "repo_config": redact(cfg),
        "health": _answer(client, "/api/health"),
        "ready": _answer(client, "/api/ready"),
        # a deployment without Docker has none of these
        "docker_ps": _optional(["docker", "ps", "--filter", "name=aether-vault", "--format",
                                "{{.Names}}\t{{.Status}}"]),
        "engine_log_tail": _optional(["docker", "logs", "--tail", "50", "aether-vault-engine"]),
    }
    try:
        probes = context.extra["probes"](repo_root)
        found["speed_probes"] = [{"label": label, "ms": ms} for label, ms in probes]
    except Exception as exc:
        found["speed_probes"] = f"(unavailable: {exc})"
    if request.migration_id:
        found["migration"] = migrations.diagnostics(repo_root, request.migration_id)

    path = out / "bundle.json"
    path.write_text(json.dumps(found, indent=2, sort_keys=True, default=str), encoding="utf-8")
    # a second check on the written bytes: a token under a key the walk above does not know
    raw_token = cfg.get("remote_api_token")
    if raw_token and raw_token in path.read_text(encoding="utf-8"):
        path.unlink()
        raise TokenLeak("internal error: a raw token was about to be written to the support bundle -- "
                        "aborted before writing. This is a bug in _redact(); please report it.")
    return {"output_dir": str(out), "files": ["bundle.json"]}
