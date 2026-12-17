"""`python -m av_server.owner_tool set`: run on the server by `av owner init` and `av owner reset-key --local`.

Reads `{"email", "key_hash", "machine_hash"?, "mac_hash"?}` from standard input, makes that account the admin
with this one key and trusts the given computer. Only someone who can run programs on the server can do this; the
key itself never reaches it."""
from __future__ import annotations

import asyncio
import json
import sys

from fastapi import HTTPException
from sqlalchemy import select

from . import accounts, edition, platform_admin
from .database import system_session_factory
from .models import DBAccount, DBAuditLog, DBDevice, DEFAULT_TENANT_ID, utcnow_naive


async def set_owner(data: dict) -> str:
    email, key_hash = str(data.get("email") or "").strip().lower(), str(data.get("key_hash") or "")
    if "@" not in email or not key_hash.startswith("scrypt$"):
        raise ValueError("email and a scrypt key_hash are required")
    async with system_session_factory() as db:
        db.info["bypass_rls"] = True
        account = (await db.execute(select(DBAccount).where(DBAccount.email == email))).scalar_one_or_none()
        if account is None:
            account = DBAccount(email=email, locale="en")
            db.add(account)
            await db.flush()
        account.platform_role, account.suspended_at = "admin", None
        account.email_verified_at = account.email_verified_at or utcnow_naive()
        await platform_admin.set_owner_key(db, account, key_hash)
        if data.get("machine_hash") or data.get("mac_hash"):
            db.add(DBDevice(account_id=account.id, machine_hash=data.get("machine_hash"),
                            mac_hash=data.get("mac_hash"), owner_trusted_at=utcnow_naive()))
        if not edition.is_cloud() and not await accounts.memberships(db, account.id):
            try:
                await accounts.add_member(db, account, DEFAULT_TENANT_ID, "owner")
            except HTTPException:
                pass  # no free seat: the key still works once one is free
        db.add(DBAuditLog(username="server-console", action="owner.key_set", status_code=200,
                          details={"account_id": account.id}, tenant_id=DEFAULT_TENANT_ID, ts=utcnow_naive()))
        await db.commit()
        return account.id


def main(argv: list[str] | None = None) -> int:
    if (sys.argv[1:] if argv is None else argv) != ["set"]:
        print("usage: python -m av_server.owner_tool set < request.json", file=sys.stderr)
        return 2
    try:
        account_id = asyncio.run(set_owner(json.loads(sys.stdin.read())))
    except (ValueError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 1
    print(json.dumps({"ok": True, "account_id": account_id}))
    return 0


if __name__ == "__main__":  # pragma: no cover - the subprocess test enters here
    raise SystemExit(main())
