"""Part of the registry server: sso providers."""


from typing import Any, Dict
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import Body, Depends, HTTPException, Request
from av_server.models import DBSsoProvider
from av_server.audit import request_audit as _audit
from av_server.services.auth import _effective_tenant_id, _identity, require_scope
from av_server import entitlements
from av_server.database import get_session
from av_server.services.settings import logger
from sqlalchemy import select
from fastapi import APIRouter


router = APIRouter()


# ---------------------------------------------------------------------------
# v1.3.3 — SSO providers. CRUD only here; the actual OIDC/SAML protocol handlers live in
# `sso_oidc.py`/`sso_saml.py`, mounted below, since they need the optional `[sso]`/`[saml]`
# extras this file itself must never require.
# ---------------------------------------------------------------------------

@router.post("/api/sso-providers", dependencies=[Depends(require_scope("admin"))])
async def create_sso_provider(request: Request, body: Dict[str, Any] = Body(...),
                              db: AsyncSession = Depends(get_session)):
    from av_server.sso_crypto import SecretsUnavailable, encrypt_config

    await entitlements.require_feature(db, _effective_tenant_id(request), "sso")
    kind = body.get("kind")
    if kind not in ("oidc", "saml"):
        raise HTTPException(status_code=422, detail="kind must be 'oidc' or 'saml'")
    name = body.get("name")
    config = body.get("config") or {}
    if not name or not isinstance(config, dict):
        raise HTTPException(status_code=422, detail="name and config are required")

    try:
        stored_config = encrypt_config(config)
    except SecretsUnavailable as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    tenant_id = _effective_tenant_id(request)
    row = DBSsoProvider(tenant_id=tenant_id, kind=kind, name=name, config=stored_config,
                       enabled=body.get("enabled", True))
    db.add(row)
    _audit(db, _identity(request), "sso_provider.create", None,
          {"provider_id": row.id, "kind": kind, "name": name}, status_code=201)
    await db.commit()
    return {"id": row.id, "kind": kind, "name": name, "enabled": row.enabled}


@router.get("/api/sso-providers", dependencies=[Depends(require_scope("admin"))])
async def list_sso_providers(request: Request, db: AsyncSession = Depends(get_session)):
    from av_server.sso_crypto import mask_config

    tenant_id = _effective_tenant_id(request)
    rows = (await db.execute(
        select(DBSsoProvider).where(DBSsoProvider.tenant_id == tenant_id)
    )).scalars().all()
    return {"providers": [
        {"id": r.id, "kind": r.kind, "name": r.name, "enabled": r.enabled,
         "config": mask_config(r.config)} for r in rows
    ]}


@router.get("/api/sso-providers/{provider_id}", dependencies=[Depends(require_scope("admin"))])
async def get_sso_provider(provider_id: str, request: Request, db: AsyncSession = Depends(get_session)):
    from av_server.sso_crypto import mask_config

    tenant_id = _effective_tenant_id(request)
    row = (await db.execute(
        select(DBSsoProvider).where(DBSsoProvider.id == provider_id, DBSsoProvider.tenant_id == tenant_id)
    )).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="SSO provider not found")
    return {"id": row.id, "kind": row.kind, "name": row.name, "enabled": row.enabled,
            "config": mask_config(row.config)}


@router.delete("/api/sso-providers/{provider_id}", dependencies=[Depends(require_scope("admin"))])
async def delete_sso_provider(provider_id: str, request: Request, db: AsyncSession = Depends(get_session)):
    tenant_id = _effective_tenant_id(request)
    row = (await db.execute(
        select(DBSsoProvider).where(DBSsoProvider.id == provider_id, DBSsoProvider.tenant_id == tenant_id)
    )).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="SSO provider not found")
    await db.execute(DBSsoProvider.__table__.delete().where(DBSsoProvider.id == provider_id))
    _audit(db, _identity(request), "sso_provider.delete", None,
          {"provider_id": provider_id}, status_code=200)
    await db.commit()
    return {"status": "deleted", "id": provider_id}


@router.get("/api/sso-providers/{provider_id}/test", dependencies=[Depends(require_scope("admin"))])
async def test_sso_provider(provider_id: str, request: Request, db: AsyncSession = Depends(get_session)):
    """`av idp test` — reachability only (fetches the IdP's own metadata document), never
    a full login round trip (that needs a real human/browser)."""
    tenant_id = _effective_tenant_id(request)
    row = (await db.execute(
        select(DBSsoProvider).where(DBSsoProvider.id == provider_id, DBSsoProvider.tenant_id == tenant_id)
    )).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="SSO provider not found")

    from av_server.sso_crypto import decrypt_config

    config = decrypt_config(row.config)
    if row.kind == "oidc":
        try:
            from av_server.sso_oidc import _oidc_metadata

            metadata = await _oidc_metadata(config["issuer"])
            return {"ok": True, "issuer": config["issuer"],
                    "authorization_endpoint": metadata.get("authorization_endpoint"),
                    "token_endpoint": metadata.get("token_endpoint")}
        except Exception as exc:
            logger.warning("idp test for %s failed: %s", provider_id, exc)
            return {"ok": False, "error": "could not fetch the issuer metadata (see server log)"}
    else:
        return {"ok": bool(config.get("idp_metadata_url") or config.get("idp_metadata_xml")),
                "note": "SAML providers are verified via a real ACS round trip "
                        "(av idp test only confirms config is present for SAML)."}
