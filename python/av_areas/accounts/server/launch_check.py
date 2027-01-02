"""`av owner launch-check`: everything that has to be true before real money changes hands. The result is stored in
the price book, and `AV_BILLING_MODE=live` refuses to start without a passed one."""
from __future__ import annotations

import asyncio
import ipaddress
import os
import time
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select

from av_core import license_check
from av_areas.accounts.server import accounts
from av_server import access, edition, mailer
from av_server.database import APP_DATABASE_URL, DATABASE_URL
from av_server.models import DBAccount, DBPriceBook, utcnow_naive
from av_areas.accounts.server.platform_admin import _audit

router = APIRouter()
_admin = Depends(access.require_platform("admin"))

RESTORE_MARKER = "restore-tested"
RESTORE_MAX_AGE_DAYS = 30
#: What only a person can confirm: the flag of `av owner launch-check` and what it means.
CONFIRMATIONS = {
    "legal": "terms, privacy, imprint and license texts were checked by someone qualified",
    "vat": "you know how VAT is reported (with Stripe you report it yourself)",
    "license_key_backup": "the private license signing key is backed up",
}


def _public_host(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        return "." in host and not host.endswith((".local", ".localhost"))


def _live_keys(env: dict) -> tuple[bool, str]:
    provider = env.get("AV_BILLING_PROVIDER", "stripe")
    if provider == "paddle":
        ok = (env.get("AV_PADDLE_API_KEY", "").startswith("pdl_live_") and bool(env.get("AV_PADDLE_WEBHOOK_SECRET"))
              and bool(env.get("AV_PADDLE_PRODUCT_ID")))
        return ok, "Paddle: a live API key, the webhook secret and the product id"
    ok = (env.get("AV_STRIPE_SECRET_KEY", "").startswith(("sk_live_", "rk_live_"))
          and bool(env.get("AV_STRIPE_WEBHOOK_SECRET")))
    return ok, "Stripe: a live secret key and the webhook secret"


def evaluate(env: dict, facts: dict, confirmed: dict, legal_gaps: list[str]) -> list[dict]:
    """The checks as `{"id", "ok", "detail"}`. `facts` is what only the running server knows."""
    public = env.get("AV_PUBLIC_URL", "")
    keys_ok, keys_detail = _live_keys(env)
    isolated = (facts["cloud"] and env.get("AV_TENANCY_ENFORCE") == "1" and env.get("AV_CAS_ISOLATION") == "isolated"
                and bool(facts["app_database_url"]))
    passwords_changed = (":av_password@" not in facts["database_url"]
                         and ":av_app_password@" not in (facts["app_database_url"] or ""))
    audit_key = env.get("AV_AUDIT_SIGNING_KEY_PATH", "")
    checks = [
        ("https", public.startswith("https://"), "AV_PUBLIC_URL starts with https://"),
        ("domain", _public_host(public), "AV_PUBLIC_URL uses a domain, not localhost or an address"),
        ("mail", facts["mail_error"] is None, facts["mail_error"] or "a test mail was accepted"),
        ("payment_keys", keys_ok, keys_detail),
        ("vat", bool(confirmed.get("vat")), CONFIRMATIONS["vat"]),
        ("legal", bool(confirmed.get("legal")) and not legal_gaps,
         "gaps left: " + ", ".join(legal_gaps) if legal_gaps else CONFIRMATIONS["legal"]),
        ("restore_test", facts["restore_age_days"] is not None and facts["restore_age_days"] <= RESTORE_MAX_AGE_DAYS,
         f"a restore was tested within {RESTORE_MAX_AGE_DAYS} days (restore-test.sh)"),
        ("two_step", not facts["without_two_step"], "every admin and developer uses two-step codes"),
        ("license_keys", bool(confirmed.get("license_key_backup")) and facts["public_license_keys"] > 0,
         "a public license key ships with the server and " + CONFIRMATIONS["license_key_backup"]),
        ("isolation", isolated, "cloud mode with tenancy, isolated storage and the restricted database role"),
        ("auth_required", bool(facts["cloud"]) or env.get("AV_REQUIRE_AUTH", "").lower() in ("1", "true", "yes", "on"),
         "anonymous access is off (cloud mode, or AV_REQUIRE_AUTH=1)"),
        ("passwords", passwords_changed, "the database passwords are not the shipped ones"),
        ("audit_signing", bool(audit_key) and Path(audit_key).is_file(), "AV_AUDIT_SIGNING_KEY_PATH names a key"),
    ]
    return [{"id": name, "ok": bool(ok), "detail": detail} for name, ok, detail in checks]


async def _try_mail(to_address: str | None) -> str | None:
    """None when a test mail was accepted, else why not."""
    if not mailer.configured() or not to_address:
        return "no mail server or no admin address is set"
    try:
        await asyncio.to_thread(mailer._send, to_address, "Aether-Vault launch check", "Mail delivery works.")
    except Exception as exc:  # any SMTP or network failure is the answer
        return f"the test mail failed: {type(exc).__name__}"
    return None


def _restore_age_days(data_dir: Path) -> float | None:
    try:
        return (time.time() - (data_dir / RESTORE_MARKER).stat().st_mtime) / 86400
    except OSError:
        return None


@router.post("/api/platform/launch-check", dependencies=[_admin])
async def launch_check(request: Request, db=Depends(accounts.platform_db)):
    body = await request.json()
    confirmed = body.get("confirmed") or {}
    gaps = [str(g) for g in body.get("legal_gaps") or []][:50]
    staff = (await db.execute(select(DBAccount).where(DBAccount.platform_role.is_not(None)))).scalars().all()
    to_address = next((a.email for a in staff if a.platform_role == "admin" and a.email), None)
    facts = {
        "cloud": edition.is_cloud(), "database_url": DATABASE_URL, "app_database_url": APP_DATABASE_URL,
        "mail_error": await _try_mail(to_address),
        "restore_age_days": _restore_age_days(Path(os.environ.get("AV_DATA_DIR", "/data"))),
        "without_two_step": [a.id for a in staff if a.totp_enabled_at is None],
        "public_license_keys": len(license_check.public_keys()),
    }
    checks = evaluate(dict(os.environ), facts, confirmed, gaps)
    passed = all(check["ok"] for check in checks)
    row = await db.get(DBPriceBook, "launch_check")
    if row is None:
        row = DBPriceBook(key="launch_check", data={})
        db.add(row)
    row.data = {"passed": passed, "at": utcnow_naive().isoformat()}
    _audit(db, request, "platform.launch_check", None, {"passed": passed,
                                                        "failed": [c["id"] for c in checks if not c["ok"]]})
    await db.commit()
    return {"passed": passed, "checks": checks}
