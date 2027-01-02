"""The sign-in providers (OIDC, SAML) of a registry. Client secrets are encrypted by the server and come back masked."""
from __future__ import annotations

import json
from pathlib import Path

from av_core.errors import AVError
from av_engine import remote
from av_engine.callsite import repository

from .. import contracts


def _client(context):
    return remote.registry(repository(context))


def _config(request: contracts.AddProvider) -> dict:
    config: dict = {
        "jit_provisioning": request.jit_provisioning,
        "claims": {"email": request.claims_email, "name": request.claims_name, "groups": request.claims_groups},
    }
    if request.kind == "oidc":
        if not (request.issuer and request.client_id):
            raise AVError("validation", "--issuer and --client-id are required for --kind oidc.")
        config.update({"issuer": request.issuer, "client_id": request.client_id})
        if request.client_secret:
            config["client_secret"] = request.client_secret
    elif request.metadata_file:
        config["idp_metadata_xml"] = Path(request.metadata_file).read_text(encoding="utf-8")
    elif request.metadata_url:
        config["idp_metadata_url"] = request.metadata_url
    else:
        raise AVError("validation", "One of --idp-metadata-url or --idp-metadata-file is required for --kind saml.")
    if request.group_roles:
        mapping = {}
        for entry in request.group_roles:
            if "=" not in entry:
                raise AVError("validation", f"--group-role must be GROUP=ROLE, got {entry!r}.")
            group_name, role_name = entry.split("=", 1)
            mapping[group_name] = role_name
        config["group_role_map"] = mapping
    if request.config_json:
        try:
            config.update(json.loads(request.config_json))
        except json.JSONDecodeError as exc:
            raise AVError("validation", f"--config-json is not valid JSON: {exc}") from None
    return config


def add(request: contracts.AddProvider, context) -> dict:
    client = _client(context)
    body = {"kind": request.kind, "name": request.name, "config": _config(request), "enabled": not request.disabled}
    return remote.call(client, "post", "/api/sso-providers", json=body, failed="Provider creation failed",
                       offline="Registry unreachable — no provider was created.",
                       errors={403: ("scope_denied", "Your token lacks the admin scope."), 422: ("validation", None)})


def listing(request: contracts.Nothing, context) -> dict:
    answer = remote.call(_client(context), "get", "/api/sso-providers", failed="List failed",
                         offline="Registry unreachable — provider list not readable.")
    return {"providers": answer.get("providers", [])}


def _missing(provider_id: str) -> dict:
    return {404: ("validation", f"No such SSO provider '{provider_id}'.")}


def show(request: contracts.OneId, context) -> dict:
    return remote.call(_client(context), "get", f"/api/sso-providers/{request.id}", failed="Show failed",
                       offline="Registry unreachable — provider not readable.", errors=_missing(request.id))


def test(request: contracts.OneId, context) -> dict:
    return remote.call(_client(context), "get", f"/api/sso-providers/{request.id}/test", failed="Test failed",
                       offline="Registry unreachable — could not run the test.", errors=_missing(request.id))


def remove(request: contracts.OneId, context) -> dict:
    remote.call(_client(context), "delete", f"/api/sso-providers/{request.id}", failed="Remove failed",
                offline="Registry unreachable — provider not removed.", errors=_missing(request.id))
    return {"id": request.id, "removed": True}
