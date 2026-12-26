#!/usr/bin/env python3
"""Phase 86 ledger: one row per requirement of the AV Driver plan, the concept and the extras file, so that nothing
can be skipped silently. A row is `open`, `done` or `blocked` (only for an outside cause). A work package is closed
with `finish`, which needs a gate evidence text and existing code and test paths.

    python scripts/driver_ledger.py build --plan todo.md [--concept FILE] [--extras FILE]
    python scripts/driver_ledger.py finish WP5 --evidence "gate green" --test tests/driver/cache
    python scripts/driver_ledger.py prove ID... --evidence "..." --test PATH      (single rows)
    python scripts/driver_ledger.py block ID... --cause owner-click --reason "needs the Dokany install"
    python scripts/driver_ledger.py status
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEDGER = ROOT / "development" / "driver-ledger.json"
CAUSES = ("lawyer", "certificate", "hardware", "owner-click")
FINAL = {"ARCH", "RULES", "OWNER", "ENV"}  # satisfied when WP17 is finished
PLAN_START = "## Phase 86"

# Concept section -> the work packages that build it (the plan's coverage table).
CONCEPT_MAP = {
    "1": ["WP17"], "2": ["WP17"], "3": ["WP17"],
    "4.1": ["WP3"], "4.2": ["WP5B", "WP6"], "4.3": ["WP4"], "4.4": ["WP5", "WP9B"], "4.5": ["WP5B", "WP7"],
    "4.6": ["WP8"], "4.7": ["WP10"], "4.8": ["WP12"], "4.9": ["WP2", "WP3", "WP5", "WP12", "WP15"],
    "5": ["WP1", "WP3"], "6.1": ["WP1"], "6.2": ["WP12"], "6.3": ["WP3"], "6.4": ["WP15"], "6.5": ["WP1"],
    "7": ["WP3"], "8": ["WP11"], "9": ["WP9"], "10": ["WP3", "WP14"], "11.1": ["WP3", "WP6"],
    "11.2": ["WP15"], "11.3": ["WP3"], "11.4": ["WP15"], "12": ["WP13"], "13": ["WP13", "WP15"],
    "14": ["WP17"], "15": ["WP17"], "16": ["WP3", "WP15"], "17": ["WP14", "WP15"], "18": ["WP12", "WP14", "WP16"],
}

# The extras file, item by item.
EXTRAS = [
    ("Training-aware readahead hints (`workload train --pattern`)", ["WP11B"]),
    ("Framework-native open: datasets that never materialize the full tree", ["WP11B"]),
    ("Content-addressed `av://` open by digest or commit", ["WP11B"]),
    ("Mount namespaces and labels with access rules for agents", ["WP11B"]),
    ("Provenance side-channel (xattr, stream, sidecar)", ["WP11B"]),
    ("Graceful degradation modes (strict, offline, hydrate-or-fail)", ["WP11B"]),
    ("Prometheus-style metrics endpoint", ["WP11B"]),
    ("Read-through for committed zip and tar archives with a stored index", ["WP5B", "WP11B"]),
    ("Snapshot diff as a virtual tree", ["WP11B"]),
    ("Sealed job input bundles with a receipt", ["WP11B"]),
    ("Windows ProjFS adapter", ["WP6"]),
    ("Low priority, owner overrode: full distributed cache fabric across arbitrary nodes", ["WP12C"]),
    ("Low priority, owner overrode: write-back caching to the registry", ["WP12C"]),
    ("Low priority, owner overrode: kernel modules", ["WP12C"]),
    ("Low priority, owner overrode: general data lake file system", ["WP12C"]),
    ("Low priority, owner overrode: auto-tuning that changes verification policy", ["WP8"]),
]


def _wps(heading: str) -> list[str]:
    """The work packages a plan heading is about."""
    if re.search(r"WP14 to WP17", heading):
        return ["WP14", "WP15", "WP16", "WP17"]
    found = re.findall(r"WP\d+[A-Z]?", heading)
    if found:
        return found
    for word, key in (("Nothing deferred", "RULES"), ("This PC", "ENV"), ("Shared files", "ARCH"),
                      ("Architecture", "ARCH"), ("Package layout", "ARCH"), ("Context", "RULES"),
                      ("Rules for", "RULES"), ("Owner decisions", "OWNER")):
        if word in heading:
            return [key]
    return ["WP17"]  # order, risks, verification, coverage


def _row_id(key: str, text: str) -> str:
    return f"{key}-{hashlib.sha1(text.encode('utf-8')).hexdigest()[:6]}"


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()[:400]


def plan_rows(text: str) -> list[dict]:
    """Every bullet, numbered step, table row and gate of the plan section of todo.md."""
    start = text.find(PLAN_START)
    lines = text[start:].split("\n") if start >= 0 else []
    rows: list[dict] = []
    needs: list[str] = ["WP17"]
    fence = False
    item: list[str] | None = None

    def flush() -> None:
        nonlocal item
        if item:
            body = _clean(" ".join(item))
            if len(body) > 3:
                rows.append({"source": "plan", "needs": list(needs), "text": body})
        item = None

    for i, line in enumerate(lines):
        if line.startswith("```"):
            flush()
            fence = not fence
            continue
        if fence:
            continue
        if line.startswith("#"):
            flush()
            needs = _wps(line)
        elif re.match(r"\s*(- |\d+\. )", line):
            flush()
            item = [re.sub(r"^\s*(- |\d+\. )(\[.\] )?", "", line)]
        elif line.startswith("**Gate"):
            flush()
            item = [line]
        elif line.startswith("|"):
            flush()
            nxt = lines[i + 1] if i + 1 < len(lines) else ""
            if re.match(r"\|[\s:|-]+\|?\s*$", line) or re.match(r"\|[\s:|-]+\|?\s*$", nxt):
                continue  # separator row, and the header row above it
            item = [line]
        elif item is not None and line.startswith(" ") and line.strip():
            item.append(line)
        else:
            flush()
    flush()
    return rows


def concept_rows(text: str) -> list[dict]:
    """The bullets and table rows of the concept, tagged with the work packages that build them."""
    rows: list[dict] = []
    needs: list[str] = []
    fence = False
    for line in text.split("\n"):
        if line.startswith("```"):
            fence = not fence
            continue
        head = re.match(r"#+ \*\*(\d+(?:\.\d+)?)[.\s]", line)
        if head and not fence:
            number = head.group(1)
            needs = CONCEPT_MAP.get(number) or CONCEPT_MAP.get(number.split(".")[0], [])
            continue
        if fence or not needs:
            continue
        if re.match(r"\s*- ", line) or (line.startswith("|") and not re.match(r"\|[\s:|-]+\|?\s*$", line)):
            body = _clean(re.sub(r"^\s*- ", "", line))
            if len(body) > 3 and not body.startswith("| ---"):
                rows.append({"source": "concept", "needs": list(needs), "text": body})
    return rows


def extras_rows() -> list[dict]:
    return [{"source": "extras", "needs": list(wps), "text": text} for text, wps in EXTRAS]


def build(plan: str, concept: str | None, previous: dict | None) -> dict:
    old = {row["id"]: row for row in (previous or {}).get("rows", [])}
    rows: list[dict] = []
    seen: set[str] = set()
    for row in plan_rows(plan) + (concept_rows(concept) if concept else []) + extras_rows():
        row["id"] = _row_id(row["needs"][0], row["source"] + row["text"])
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        row.update({k: v for k, v in old.get(row["id"], {}).items() if k in ("status", "evidence", "cause", "reason")})
        row.setdefault("status", "open")
        rows.append(row)
    if concept is None:  # keep the concept rows of an earlier build, the file is not in the repository
        rows += [r for r in old.values() if r["source"] == "concept" and r["id"] not in seen]
    return {"version": 1, "generated": date.today().isoformat(),
            "finished": (previous or {}).get("finished", {}), "proven": (previous or {}).get("proven", {}), "rows": rows}


def settle(ledger: dict) -> None:
    """Rows whose work packages are all finished become done."""
    finished = set(ledger["finished"])
    for row in ledger["rows"]:
        if row["status"] == "blocked":
            continue
        if row["id"] in ledger.get("proven", {}):
            row["status"], row["evidence"] = "done", ledger["proven"][row["id"]]["evidence"]
            continue
        wanted = {n for n in row["needs"] if n not in FINAL}
        final_ok = "WP17" in finished or not any(n in FINAL for n in row["needs"])
        if wanted <= finished and final_ok:
            last = [ledger["finished"][n] for n in row["needs"] if n in ledger["finished"]]
            row["status"] = "done"
            row["evidence"] = (last[-1]["evidence"] if last else ledger["finished"]["WP17"]["evidence"])
        else:
            row["status"] = "open"


def finish(ledger: dict, wp: str, evidence: str, paths: list[str], root: Path = ROOT) -> list[str]:
    """Closes a work package; returns the problems that stop it."""
    problems = [f"{p} does not exist" for p in paths if not (root / p).exists()]
    if len(evidence.strip()) < 8:
        problems.append("evidence is too short to be a gate result")
    if problems:
        return problems
    ledger["finished"][wp] = {"evidence": evidence.strip(), "paths": paths, "date": date.today().isoformat()}
    settle(ledger)
    return []


def prove(ledger: dict, ids: list[str], evidence: str, paths: list[str], root: Path = ROOT) -> list[str]:
    """Closes single rows of a work package that is not finished as a whole; the same demands as `finish`, per row."""
    known = {row["id"] for row in ledger["rows"]}
    problems = [f"unknown row {i}" for i in ids if i not in known]
    problems += [f"{p} does not exist" for p in paths if not (root / p).exists()]
    if len(evidence.strip()) < 8 or not paths:
        problems.append("a row needs evidence and a test or code path")
    if problems:
        return problems
    for i in ids:
        ledger.setdefault("proven", {})[i] = {"evidence": evidence.strip(), "paths": paths, "date": date.today().isoformat()}
    settle(ledger)
    return []


def block(ledger: dict, ids: list[str], cause: str, reason: str) -> list[str]:
    if cause not in CAUSES:
        return [f"cause must be one of {', '.join(CAUSES)}"]
    known = {row["id"]: row for row in ledger["rows"]}
    missing = [i for i in ids if i not in known]
    if missing or not reason.strip():
        return [f"unknown row {i}" for i in missing] or ["a reason is required"]
    for i in ids:
        known[i].update(status="blocked", cause=cause, reason=reason.strip())
    return []


def check(ledger: dict, root: Path = ROOT) -> list[str]:
    """Why the phase is not complete yet."""
    problems = []
    open_rows = [r for r in ledger["rows"] if r["status"] == "open"]
    if open_rows:
        by_wp: dict[str, int] = {}
        for r in open_rows:
            by_wp[r["needs"][0]] = by_wp.get(r["needs"][0], 0) + 1
        problems.append(f"{len(open_rows)} open rows: " + ", ".join(f"{k} {v}" for k, v in sorted(by_wp.items())))
    problems += [f"{r['id']} is blocked without an allowed cause" for r in ledger["rows"]
                 if r["status"] == "blocked" and r.get("cause") not in CAUSES]
    for wp, info in {**ledger["finished"], **ledger.get("proven", {})}.items():
        problems += [f"{wp}: {p} is gone" for p in info["paths"] if not (root / p).exists()]
    return problems


def status(ledger: dict) -> str:
    per: dict[str, dict[str, int]] = {}
    for r in ledger["rows"]:
        per.setdefault(r["needs"][0], {}).setdefault(r["status"], 0)
        per[r["needs"][0]][r["status"]] += 1
    out = [f"{k:<6} " + " ".join(f"{s}={n}" for s, n in sorted(v.items())) for k, v in sorted(per.items())]
    total = {s: sum(1 for r in ledger["rows"] if r["status"] == s) for s in ("open", "done", "blocked")}
    return "\n".join(out + [f"total  {total}  finished: {', '.join(ledger['finished']) or '-'}"])


def _load(path: Path) -> dict | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _save(path: Path, ledger: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((json.dumps(ledger, indent=1, ensure_ascii=False) + "\n").encode("utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--ledger", type=Path, default=LEDGER)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("build")
    p.add_argument("--plan", type=Path, default=ROOT / "todo.md")
    p.add_argument("--concept", type=Path)
    p = sub.add_parser("finish")
    p.add_argument("wp")
    p.add_argument("--evidence", required=True)
    p.add_argument("--test", action="append", default=[])
    p.add_argument("--code", action="append", default=[])
    p = sub.add_parser("prove")
    p.add_argument("ids", nargs="+")
    p.add_argument("--evidence", required=True)
    p.add_argument("--test", action="append", default=[])
    p.add_argument("--code", action="append", default=[])
    p = sub.add_parser("block")
    p.add_argument("ids", nargs="+")
    p.add_argument("--cause", required=True)
    p.add_argument("--reason", required=True)
    sub.add_parser("status")
    sub.add_parser("check")
    args = parser.parse_args(argv)

    ledger = _load(args.ledger)
    problems: list[str] = []
    if args.cmd == "build":
        concept = args.concept.read_text(encoding="utf-8") if args.concept else None
        ledger = build(args.plan.read_text(encoding="utf-8"), concept, ledger)
        settle(ledger)
    elif ledger is None:
        print("no ledger yet: run `build` first", file=sys.stderr)
        return 2
    elif args.cmd == "finish":
        problems = finish(ledger, args.wp, args.evidence, args.test + args.code)
    elif args.cmd == "prove":
        problems = prove(ledger, args.ids, args.evidence, args.test + args.code)
    elif args.cmd == "block":
        problems = block(ledger, args.ids, args.cause, args.reason)
    else:
        problems = check(ledger) if args.cmd == "check" else []
        if args.cmd == "status":
            print(status(ledger))
    if args.cmd in ("finish", "prove", "block") and problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    if args.cmd == "check":
        print("\n".join(problems) or "ledger complete")
        return 1 if problems else 0
    if args.cmd in ("build", "finish", "prove", "block"):
        _save(args.ledger, ledger)
        print(status(ledger))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
