"""`audit_chain_verify.verify_export` against its Lean model (symbolic chain, real sha256 in Python)."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases
from av_areas.governance.rules import verify_export
from av_core.audit_chain import compute_chain_hash


def _chain(n):
    rows, prev = [], None
    for i in range(n):
        row = {"id": i + 1, "ts": f"2026-01-01T00:00:{i:02d}", "username": f"user{i}", "action": "commit.push",
               "project_id": "p", "status_code": 200, "details": {"i": i}}
        row["chain_hash"] = compute_chain_hash(prev, row["ts"], row["username"], row["action"], row["project_id"],
                                               row["status_code"], row["details"])
        prev = row["chain_hash"]
        rows.append(row)
    return rows


def test_python_matches_the_lean_model():
    cases = load_cases("audit_chain")["cases"]
    assert len(cases) >= 200
    seen = set()
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        rows, i, op = _chain(g["rows"]), g["index"], g["op"]
        if op == "tamper":
            rows[i] = {**rows[i], "username": "mallory"}
        elif op == "delete":
            rows = rows[:i] + rows[i + 1:]
        elif op == "swap" and i + 1 < len(rows):
            rows[i], rows[i + 1] = rows[i + 1], rows[i]
        elif op == "truncate":
            rows = rows[:i]
        assert len(rows) == want["length"], (index, g)
        result = verify_export(rows, None)
        assert result["ok"] == want["ok"], (index, g)
        assert result["checked"] == want["checked"], (index, g)
        if not want["ok"]:
            assert [r["id"] for r in rows].index(result["broken_at_id"]) == want["broken_index"], (index, g)
        seen.add((op, want["ok"]))
    assert ("truncate", True) in seen and ("tamper", False) in seen and ("delete", False) in seen
