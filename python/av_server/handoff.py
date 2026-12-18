"""Browser sign-in handoff: `av webui` must not put the long-lived API token in a URL or in the browser's storage.

The CLI, holding the real credential, asks `POST /api/auth/handoff` for a single-use code (60 s) and opens
`<ui>/#handoff=<code>`. A URL fragment never reaches a server, proxy log or Referer header. The page redeems the
code once for a short-lived access token that lives in memory only, plus an HttpOnly refresh cookie. Only hashes are
stored, in Redis, so every replica sees them and a stolen store reveals nothing usable."""
from __future__ import annotations

import hashlib
import json
import secrets
import time
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

router = APIRouter()

CODE_TTL = 60
ACCESS_TTL = 3600
REFRESH_TTL = 7 * 86400
COOKIE = "av_handoff"
COOKIE_PATH = "/api/auth/handoff/refresh"
PREFIX = "av:handoff:"


def _h(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _key(kind: str, raw: str) -> str:
    return f"{PREFIX}{kind}:{_h(raw)}"


async def _take(redis: Any, key: str) -> dict | None:
    """Reads and deletes in one step, so a code or refresh token works once even across replicas."""
    raw = await redis.execute_command("GETDEL", key)
    return json.loads(raw) if raw else None


def source_hash(bearer: str) -> str:
    """What a handoff remembers of the credential that created it, so a revoked source ends the session."""
    return _h(bearer)


async def issue_code(redis: Any, principal: Any, source: str | None = None) -> str:
    code = secrets.token_urlsafe(32)
    record = {"username": principal.username, "tenant_id": principal.tenant_id, "scopes": list(principal.scopes),
              "granted": list(principal.granted), "src": source}
    await redis.set(_key("code", code), json.dumps(record), ex=CODE_TTL)
    return code


async def issue_for_session(redis: Any, access_token: str) -> str:
    """A one-time code for an already-issued sign-in session (SSO callbacks), so the browser never sees that
    session's token in a URL. Redeeming returns the session token as is; there is no refresh cookie."""
    code = secrets.token_urlsafe(32)
    await redis.set(_key("code", code), json.dumps({"access_token": access_token}), ex=CODE_TTL)
    return code


async def _mint(redis: Any, record: dict) -> tuple[str, str]:
    """The chain has one absolute end (`until`, set at the first redeem): refreshing never extends it."""
    record = {**record, "until": record.get("until") or time.time() + REFRESH_TTL}
    left = max(1, int(record["until"] - time.time()))
    access, refresh = "avh_" + secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    await redis.set(_key("acc", access), json.dumps(record), ex=min(ACCESS_TTL, left))
    await redis.set(_key("ref", refresh), json.dumps(record), ex=min(REFRESH_TTL, left))
    return access, refresh


async def _live(record: dict, alive: Any) -> bool:
    if record.get("until", float("inf")) < time.time():
        return False
    return not (alive and record.get("src") and not await alive(record["src"]))


async def resolve_access(redis: Any, raw_token: str, alive: Any = None) -> dict | None:
    """The identity record behind a handoff access token, or None. Cheap prefix test first: other tokens never reach Redis."""
    if not raw_token.startswith("avh_"):
        return None
    raw = await redis.get(_key("acc", raw_token))
    record = json.loads(raw) if raw else None
    return record if record is not None and await _live(record, alive) else None


def _response(access: str, refresh: str, record: dict) -> JSONResponse:
    response = JSONResponse({"access_token": access, "token_type": "bearer", "expires_in": ACCESS_TTL,
                             "username": record["username"]})
    response.set_cookie(COOKIE, refresh, max_age=REFRESH_TTL, path=COOKIE_PATH, httponly=True, secure=True, samesite="strict")
    response.headers["Cache-Control"] = "no-store"
    return response


async def redeem(redis: Any, code: str, alive: Any = None) -> JSONResponse:
    record = await _take(redis, _key("code", code)) if isinstance(code, str) and 0 < len(code) <= 128 else None
    if record is None or not await _live(record, alive):
        raise HTTPException(status_code=401, detail={"error": "invalid_handoff_code"})
    if "access_token" in record:
        response = JSONResponse({"access_token": record["access_token"], "token_type": "bearer"})
        response.headers["Cache-Control"] = "no-store"
        return response
    return _response(*(await _mint(redis, record)), record)


async def refresh(redis: Any, cookie: str | None, alive: Any = None) -> JSONResponse:
    record = await _take(redis, _key("ref", cookie)) if cookie and len(cookie) <= 128 else None
    if record is None or not await _live(record, alive):
        raise HTTPException(status_code=401, detail={"error": "invalid_handoff_session"})
    return _response(*(await _mint(redis, record)), record)


def routes(get_redis, get_principal, alive=None) -> APIRouter:
    """Builds the router; `server.py` supplies the Redis client and the caller's resolved principal."""
    api = APIRouter()

    @api.post("/api/auth/handoff")
    async def create(request: Request):
        principal = get_principal(request)
        if principal is None or principal.auth_method == "anonymous":
            raise HTTPException(status_code=401, detail={"error": "sign_in_required"})
        bearer = request.headers.get("authorization", "")[7:].strip()
        source = source_hash(bearer) if bearer else None
        return {"code": await issue_code(get_redis(), principal, source), "expires_in": CODE_TTL}

    @api.post("/api/auth/handoff/redeem")
    async def redeem_route(body: dict):
        return await redeem(get_redis(), body.get("code"), alive)

    @api.post("/api/auth/handoff/refresh")
    async def refresh_route(request: Request):
        return await refresh(get_redis(), request.cookies.get(COOKIE), alive)

    return api
