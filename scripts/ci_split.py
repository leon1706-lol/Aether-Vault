"""Divide a test run into parts for separate CI jobs, and prove that together they ran everything.

`pytest --av-part 1/3 --av-ids ids.json` (the hook in `tests/conftest.py`) runs one part.
    python scripts/ci_split.py check FOLDER        every ids file: the parts of each group add up, nothing twice
    python scripts/ci_split.py update JUNIT.xml... rewrite `tests/.durations.json`, which balances the parts
"""
import argparse
import json
import statistics
import sys
import xml.etree.ElementTree as ElementTree
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DURATIONS = ROOT / "tests" / ".durations.json"


def assign(keys, weights, parts):
    """Which part (0-based) each key belongs to: the longest first, each into the lightest part so far. A key
    without a stored time weighs the median of the others, so new files spread out."""
    default = statistics.median(weights.values()) if weights else 1.0
    loads = [0.0] * parts
    chosen = {}
    for key in sorted(set(keys), key=lambda k: (-weights.get(k, default), k)):
        part = min(range(parts), key=lambda i: (loads[i], i))
        chosen[key] = part
        loads[part] += weights.get(key, default)
    return chosen


def select(node_ids, weights, part, parts, by="file"):
    """The node ids of part `part` of `parts` (1-based). `by="file"` keeps a file's tests together."""
    key = (lambda node: node.split("::")[0]) if by == "file" else (lambda node: node)
    chosen = assign([key(node) for node in node_ids], weights, parts)
    return [node for node in node_ids if chosen[key(node)] == part - 1]


def read_durations(path=DURATIONS):
    return json.loads(Path(path).read_text(encoding="utf-8")) if Path(path).is_file() else {}


def durations_from_junit(paths, root=ROOT):
    """Seconds per test file, from junit reports (`classname` names the module)."""
    totals = defaultdict(float)
    for path in paths:
        for case in ElementTree.parse(path).iter("testcase"):
            words = (case.get("classname") or "").split(".")
            while words and not (root / ("/".join(words) + ".py")).is_file():
                words.pop()  # what follows the module is a class
            if words:
                totals["/".join(words) + ".py"] += float(case.get("time") or 0)
    return {name: round(seconds, 2) for name, seconds in sorted(totals.items())}


def check(folder):
    """Problems in the ids files under `folder`. Each says its group, part, what it collected and what it ran."""
    groups = defaultdict(list)
    for path in sorted(Path(folder).rglob("ids-*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        groups[record["group"]].append(record)
    problems = [] if groups else [f"no ids files under {folder}"]
    for group, records in sorted(groups.items()):
        parts = records[0]["parts"]
        missing = sorted(set(range(1, parts + 1)) - {r["part"] for r in records})
        if missing:
            problems.append(f"{group}: part(s) {missing} did not report")
            continue
        collected = set(records[0]["collected"])
        if any(set(r["collected"]) != collected for r in records):
            problems.append(f"{group}: the parts did not collect the same tests")
        ran = Counter(node for r in records for node in r["ran"])
        lost, twice = sorted(collected - set(ran)), sorted(n for n, count in ran.items() if count > 1)
        if lost:
            problems.append(f"{group}: {len(lost)} test(s) in no part, first {lost[0]}")
        if twice:
            problems.append(f"{group}: {len(twice)} test(s) in two parts, first {twice[0]}")
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check").add_argument("folder", type=Path)
    update = sub.add_parser("update")
    update.add_argument("junit", nargs="+", type=Path)
    update.add_argument("--out", type=Path, default=DURATIONS)
    args = parser.parse_args(argv)
    if args.command == "update":
        found = durations_from_junit(args.junit)
        args.out.write_text(json.dumps(found, indent=0, sort_keys=True) + "\n", encoding="utf-8")
        print(f"{len(found)} files")
        return 0
    problems = check(args.folder)
    for problem in problems:
        print(f"::error::{problem}", file=sys.stderr)
    if not problems:
        print("every collected test ran in exactly one part")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
