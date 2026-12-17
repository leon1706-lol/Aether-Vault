"""Client-side, independent audit-chain verification (v1.3.3) — the logic behind
`av audit verify --export`. Reuses the server's own hash formula
(`av_server.audit_chain.compute_chain_hash`, dependency-free stdlib) so a local
recomputation is byte-for-byte comparable without asking the server to grade its own
homework.
"""
from __future__ import annotations


def verify_export(rows: list[dict], public_key_hex: str | None, expect_last_hash: str | None = None) -> dict:
    """`rows` is the parsed jsonl export (`av audit export --format jsonl`), already in
    ascending id order. Returns the same shape the live `/api/admin/audit/verify` route
    does, so both CLI paths render identically."""
    from av_server.audit_chain import compute_chain_hash

    prev_hash = None
    signature_checks = {"verified": 0, "failed": 0, "absent": 0}
    checked = 0
    for row in rows:
        prev_hash = row.get("pruned_prev") or prev_hash  # pruned rows leave their hash behind
        expected = compute_chain_hash(
            prev_hash, row.get("ts"), row.get("username"), row.get("action"),
            row.get("project_id"), row.get("status_code"), row.get("details"),
        )
        if expected != row.get("chain_hash"):
            return {
                "ok": False, "broken_at_id": row.get("id"), "checked": checked,
                "signature_checks": signature_checks,
            }
        signature = row.get("signature")
        if signature:
            if public_key_hex and _verify_signature(row["chain_hash"], signature, public_key_hex):
                signature_checks["verified"] += 1
            else:
                signature_checks["failed"] += 1
        else:
            signature_checks["absent"] += 1
        prev_hash = row["chain_hash"]
        checked += 1

    last_hash = rows[-1]["chain_hash"] if rows else None
    result = {
        "ok": True, "checked": checked,
        "last_id": rows[-1]["id"] if rows else None,
        "last_hash": last_hash,
        "signature_checks": signature_checks,
    }
    if expect_last_hash is not None and last_hash != expect_last_hash:
        result.update(ok=False, head_mismatch=True, broken_at_id=None)
    return result


def _verify_signature(chain_hash: str, signature_hex: str, public_key_hex: str) -> bool:
    try:
        from av_server.audit_signing import verify

        return verify(chain_hash, signature_hex, public_key_hex)
    except ImportError:
        return False
