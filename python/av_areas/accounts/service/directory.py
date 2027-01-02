"""Tokens, users, roles and workspaces of a registry."""
from __future__ import annotations

import json

from av_core.errors import AVError
from av_engine import remote
from av_engine.callsite import repository

from .. import contracts


def _client(context):
    return remote.registry(repository(context))


def _admin(context, what: str, method: str, path: str, **request):
    return remote.administer(_client(context), method, path, what=what, **request)


def create_token(request: contracts.CreateToken, context) -> dict:
    body: dict = {"name": request.name}
    if request.scopes:
        body["scopes"] = sorted(set(request.scopes))
    if request.expires_in_days is not None and request.no_expiry:
        raise AVError("validation", "--expires-in-days and --no-expiry are mutually exclusive.")
    if request.expires_in_days is not None:
        body["expires_in_days"] = request.expires_in_days
    if request.no_expiry:
        body["no_expiry"] = True
    return remote.call(
        _client(context), "post", "/api/tokens", json=body, failed="Token creation failed",
        offline="Registry unreachable — no token was created.",
        errors={401: ("auth_failed", "Registry rejected the request (401)."),
                403: ("scope_denied", "Your token lacks the token:write scope required to mint tokens.")})


def list_tokens(request: contracts.Nothing, context) -> dict:
    answer = remote.call(_client(context), "get", "/api/tokens", failed="List failed",
                         offline="Registry unreachable — token list not readable.")
    return {"tokens": answer.get("tokens", [])}


def revoke_token(request: contracts.OneId, context) -> dict:
    remote.call(_client(context), "post", f"/api/tokens/{request.id}/revoke", failed="Revoke failed",
                offline="Registry unreachable — token not revoked.",
                errors={404: ("validation", f"No such token '{request.id}' on your tenant.")})
    return {"id": request.id, "revoked": True}


def scim_status(request: contracts.Nothing, context) -> dict:
    client = _client(context)
    try:
        resp = remote.send(client, "get", "/scim/v2/ServiceProviderConfig")
    except Exception as exc:
        raise AVError("unreachable_queued", "Registry unreachable — could not check SCIM status.") from exc
    return {"mounted": resp.status_code in (200, 401, 403), "status_code": resp.status_code}


def create_scim_token(request: contracts.CreateToken, context) -> dict:
    """The token an identity provider signs its provisioning requests with, and where to send them."""
    client = _client(context)
    body: dict = {"name": request.name, "scopes": ["scim"]}
    if request.expires_in_days is not None:
        body["expires_in_days"] = request.expires_in_days
    result = remote.call(client, "post", "/api/tokens", json=body, failed="Token creation failed",
                         offline="Registry unreachable — no SCIM token was created.",
                         errors={403: ("scope_denied", "Your token lacks the token:write scope.")})
    context.extra.get("endpoint", lambda url: None)(f"{client.server_url}/scim/v2")
    return result


def create_user(request: contracts.CreateUser, context) -> dict:
    body = {"username": request.username}
    if request.email:
        body["email"] = request.email
    if request.display_name:
        body["display_name"] = request.display_name
    return remote.call(
        _client(context), "post", "/api/users", json=body, failed="User creation failed",
        offline="Registry unreachable — no user was created.",
        errors={401: ("auth_failed", "Registry rejected the request (401)."),
                403: ("scope_denied", "Your token lacks the user:write scope.")})


def list_users(request: contracts.Nothing, context) -> dict:
    answer = remote.call(_client(context), "get", "/api/users", failed="List failed",
                         offline="Registry unreachable — user list not readable.")
    return {"users": answer.get("users", [])}


def suspend_user(request: contracts.OneId, context) -> dict:
    remote.call(_client(context), "post", f"/api/users/{request.id}/suspend", failed="Suspend failed",
                offline="Registry unreachable — user not suspended.",
                errors={404: ("validation", f"No such user '{request.id}' on your tenant.")})
    return {"id": request.id, "suspended": True}


def show_user(request: contracts.OneId, context) -> dict:
    return _admin(context, "user show", "GET", f"/api/users/{request.id}", missing=f"No such user '{request.id}'.")


def delete_user(request: contracts.OneId, context) -> dict:
    return _admin(context, "user delete", "DELETE", f"/api/users/{request.id}", missing=f"No such user '{request.id}'.")


def list_roles(request: contracts.Nothing, context) -> dict:
    answer = remote.call(_client(context), "get", "/api/roles", failed="List failed",
                         offline="Registry unreachable — role list not readable.")
    return {"roles": answer.get("roles", [])}


def grant_role(request: contracts.RoleGrant, context) -> dict:
    body = {"subject_type": request.subject_type, "subject_id": request.subject_id, "role_id": request.role_id}
    if request.project_id:
        body["scope_type"] = "project"
        body["scope_id"] = request.project_id
    return remote.call(_client(context), "post", "/api/role-bindings", json=body, failed="Grant failed",
                       offline="Registry unreachable — nothing granted.",
                       errors={403: ("scope_denied", "Your token lacks the user:write scope.")})


def list_bindings(request: contracts.Bindings, context) -> dict:
    params = {"subject_id": request.subject_id} if request.subject_id else None
    answer = remote.call(_client(context), "get", "/api/role-bindings", params=params, failed="List failed",
                         offline="Registry unreachable — bindings not readable.")
    return {"bindings": answer.get("bindings", [])}


def revoke_binding(request: contracts.OneId, context) -> dict:
    remote.call(_client(context), "post", f"/api/role-bindings/{request.id}/revoke", failed="Revoke failed",
                offline="Registry unreachable — nothing revoked.",
                errors={404: ("validation", f"No such binding '{request.id}'.")})
    return {"id": request.id, "revoked": True}


def show_role(request: contracts.OneId, context) -> dict:
    return _admin(context, "role show", "GET", f"/api/roles/{request.id}", missing=f"No such role '{request.id}'.")


def create_role(request: contracts.CreateRole, context) -> dict:
    body = {"name": request.name, "permissions": list(request.scopes)}
    if request.description:
        body["description"] = request.description
    return _admin(context, "role create", "POST", "/api/roles", json=body)


def create_tenant(request: contracts.CreateTenant, context) -> dict:
    return remote.call(_client(context), "post", "/api/tenants", json={"slug": request.slug, "name": request.name},
                       failed="Tenant creation failed", offline="Registry unreachable — no tenant was created.",
                       errors={403: ("scope_denied", "Your token lacks the admin scope.")})


def _tenant(context, what: str, method: str, ref: str, tail: str = "", **request) -> dict:
    return _admin(context, what, method, f"/api/tenants/{ref}{tail}", missing=f"No such tenant '{ref}'.", **request)


def show_tenant(request: contracts.OneTenant, context) -> dict:
    path = f"/api/tenants/{request.ref}" if request.ref else "/api/tenants/me"
    return _admin(context, "tenant show", "GET", path, missing=f"No such tenant '{request.ref}'.")


def list_tenants(request: contracts.ListTenants, context) -> dict:
    return _admin(context, "tenant list", "GET", "/api/tenants",
                  params={"status": request.status} if request.status else None)


def update_tenant(request: contracts.UpdateTenant, context) -> dict:
    body: dict = {}
    if request.name is not None:
        body["name"] = request.name
    if request.settings_json is not None:
        try:
            body["settings"] = json.loads(request.settings_json)
        except ValueError:
            raise AVError("validation", "--settings must be a JSON object.") from None
    if not body:
        raise AVError("validation", "Give --name and/or --settings.")
    return _tenant(context, "tenant update", "PATCH", request.ref, json=body)


def suspend_tenant(request: contracts.OneTenant, context) -> dict:
    return _tenant(context, "tenant suspend", "POST", request.ref, "/suspend")


def resume_tenant(request: contracts.OneTenant, context) -> dict:
    return _tenant(context, "tenant resume", "POST", request.ref, "/resume")


def show_entitlements(request: contracts.OneTenant, context) -> dict:
    return _tenant(context, "tenant entitlements show", "GET", request.ref, "/entitlements")


def set_entitlements(request: contracts.SetEntitlements, context) -> dict:
    if request.clear == bool(request.plan or request.seats is not None or request.features):
        raise AVError("validation", "Give --clear, or --plan/--seats/--feature (not both).")
    body: dict = {"plan": None} if request.clear else {
        k: v for k, v in (("plan", request.plan), ("seats", request.seats), ("features", list(request.features) or None))
        if v is not None}
    return _tenant(context, "tenant entitlements set", "PUT", request.ref, "/entitlements", json=body)
