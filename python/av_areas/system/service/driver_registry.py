"""The registry's side of workloads: company rules, cluster issuers, bindings and mount profiles."""
from __future__ import annotations

from typing import Any

from av_engine import remote
from av_engine.callsite import repository

from .. import contracts


def _ask(context, what: str, method: str, path: str, body: dict | None = None, missing: str = "Not found.") -> Any:
    """The frame's `registry` hook does the request; without one the call's repository names the registry."""
    hook = context.extra.get("registry")
    if hook:
        return hook(what, method, path, body, missing)
    return remote.administer(remote.registry(repository(context)), method, path, what=what, json=body, missing=missing)


def policy(request: contracts.Nothing, context) -> dict:
    return _ask(context, "driver policy show", "GET", "/api/driver/policy")


def add_issuer(request: contracts.WorkloadIssuer, context) -> dict:
    body = {"name": request.name, "issuer": request.issuer, "audience": request.audience, "jwks_uri": request.jwks_uri}
    if request.jwks is not None:
        body["jwks"] = request.jwks
    return _ask(context, "driver workload issuer add", "POST", "/api/workload/issuers", body)


def issuers(request: contracts.Nothing, context) -> dict:
    return {"issuers": _ask(context, "driver workload issuer list", "GET", "/api/workload/issuers")}


def remove_issuer(request: contracts.DriverNamed, context) -> dict:
    return _ask(context, "driver workload issuer remove", "DELETE", f"/api/workload/issuers/{request.name}",
                missing=f"No issuer is named {request.name}.")


def bind(request: contracts.WorkloadBinding, context) -> dict:
    return _ask(context, "driver workload bind", "POST", "/api/workload/bindings",
                {"issuer": request.issuer, "namespace": request.namespace, "service_account": request.service_account,
                 "project_id": request.project_id, "limits": request.limits}, missing="No such issuer or project.")


def bindings(request: contracts.Nothing, context) -> dict:
    return {"bindings": _ask(context, "driver workload bindings", "GET", "/api/workload/bindings")}


def unbind(request: contracts.DriverNamed, context) -> dict:
    return _ask(context, "driver workload unbind", "DELETE", f"/api/workload/bindings/{request.name}",
                missing="No such binding.")


def set_profile(request: contracts.MountProfile, context) -> dict:
    return _ask(context, "driver workload profile set", "PUT", f"/api/driver/profiles/{request.name}",
                {"project_id": request.project_id, "refs": list(request.refs), "mode": request.mode,
                 "limits": request.limits})


def profiles(request: contracts.Nothing, context) -> dict:
    return {"profiles": _ask(context, "driver workload profile list", "GET", "/api/driver/profiles")}


def remove_profile(request: contracts.DriverNamed, context) -> dict:
    return _ask(context, "driver workload profile remove", "DELETE", f"/api/driver/profiles/{request.name}",
                missing="No such profile.")
