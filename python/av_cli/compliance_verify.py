"""Offline check of a compliance evidence pack: the archive's signature, then the audit chain inside it."""
from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile

_COMMENT = re.compile(rb"av-evidence-v1:([0-9a-f]{64}):([0-9a-f]{128})\Z")


def verify_pack(data: bytes, public_key_hex: str | None = None) -> dict:
    from av_server.audit_signing import verify

    found = _COMMENT.search(data[-250:])
    if not found or data[-len(found[0]) - 2:-len(found[0])] != len(found[0]).to_bytes(2, "little"):
        return {"ok": False, "reason": "not a signed evidence pack"}
    public, signature = found[1].decode(), found[2].decode()
    body = data[:-len(found[0]) - 2] + b"\x00\x00"
    if public_key_hex and public_key_hex.lower() != public:
        return {"ok": False, "reason": "signed with a different key", "public_key": public}
    if not verify(hashlib.sha256(body).hexdigest(), signature, public):
        return {"ok": False, "reason": "the signature does not match: the file was changed", "public_key": public}

    from .audit_chain_verify import verify_export

    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        summary = json.loads(archive.read("summary.json"))
        rows = [json.loads(line) for line in archive.read("audit.jsonl").splitlines()]
    broken = next((r["id"] for r in rows if not verify_export([{**r, "pruned_prev": r["prev_hash"]}], None)["ok"]), None)
    if broken is not None:
        return {"ok": False, "reason": f"the audit chain is broken at entry {broken}", "public_key": public}
    return {"ok": True, "public_key": public, "key_checked": bool(public_key_hex), "audit_entries": len(rows),
            "workspace": summary["workspace"], "generated_at": summary["generated_at"]}
