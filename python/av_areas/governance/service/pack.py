"""The compliance evidence pack: fetched from the registry, and checked without any server (the archive's
signature, then the audit chain inside it)."""
from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from pathlib import Path

from av_core.errors import AVError
from av_core.signing import verify_hex
from av_engine import remote
from av_engine.callsite import repository

from .. import contracts, rules

_COMMENT = re.compile(rb"av-evidence-v1:([0-9a-f]{64}):([0-9a-f]{128})\Z")


def verify_pack(data: bytes, public_key_hex: str | None = None) -> dict:
    found = _COMMENT.search(data[-250:])
    if not found or data[-len(found[0]) - 2:-len(found[0])] != len(found[0]).to_bytes(2, "little"):
        return {"ok": False, "reason": "not a signed evidence pack"}
    public, signature = found[1].decode(), found[2].decode()
    body = data[:-len(found[0]) - 2] + b"\x00\x00"
    if public_key_hex and public_key_hex.lower() != public:
        return {"ok": False, "reason": "signed with a different key", "public_key": public}
    if not verify_hex(hashlib.sha256(body).hexdigest(), signature, public):
        return {"ok": False, "reason": "the signature does not match: the file was changed", "public_key": public}

    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        summary = json.loads(archive.read("summary.json"))
        rows = [json.loads(line) for line in archive.read("audit.jsonl").splitlines()]
    broken = next((r["id"] for r in rows if not rules.verify_export([{**r, "pruned_prev": r["prev_hash"]}], None)["ok"]), None)
    if broken is not None:
        return {"ok": False, "reason": f"the audit chain is broken at entry {broken}", "public_key": public}
    return {"ok": True, "public_key": public, "key_checked": bool(public_key_hex), "audit_entries": len(rows),
            "workspace": summary["workspace"], "generated_at": summary["generated_at"]}


def _checked(data: bytes, public_key: str | None) -> dict:
    result = verify_pack(data, public_key)
    if not result["ok"]:
        raise AVError("validation", f"Verification failed: {result['reason']}.")
    return result


def export(request: contracts.ExportPack, context) -> dict:
    """Downloads the signed pack and writes it only after it checked out."""
    client = remote.registry(repository(context))
    try:
        resp = remote.send(client, "post", "/api/compliance/export", timeout=600)
    except Exception as exc:
        refused = getattr(exc, "av_code", None)
        raise AVError(refused or "unreachable_queued", str(exc) if refused else "Registry unreachable.") from exc
    if resp.status_code >= 400:
        raise AVError("scope_denied" if resp.status_code == 403 else "validation",
                      f"Export failed: HTTP {resp.status_code} {resp.text[:200]}")
    result = _checked(resp.content, None)
    Path(request.out_path).write_bytes(resp.content)
    return {**result, "file": request.out_path}


def verify(request: contracts.VerifyPack, context) -> dict:
    return _checked(Path(request.pack).read_bytes(), request.public_key)
